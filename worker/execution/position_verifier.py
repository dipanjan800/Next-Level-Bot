"""Broker-side SL/TP child order verification and DB-vs-Delta position reconciler."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal, cast

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from worker.db import fetch_all
from worker.execution.api_errors import (
    KILL_SL_TP_VERIFY_THRESHOLD,
    record_sl_tp_verify_api_error,
    record_sl_tp_verify_success,
    reset_sl_tp_verify_counter,
)
from worker.execution.delta_orders import DeltaOrderClient, get_default_delta_client
from worker.execution.fill_detector import close_filled_trade_from_fills, poll_position
from worker.risk.kill_switch import (
    InvalidTransitionError,
    KillSwitchState,
    log_reconciliation_failed,
    read_current_state,
    transition_to_halted_auto,
)
from worker.risk.startup_products import PRODUCT_REGISTRY, is_symbol_disabled

__all__ = [
    "MIN_SL_TP_VERIFY_AGE_SECONDS",
    "reconcile_positions",
    "verify_sl_tp_present",
]

MIN_SL_TP_VERIFY_AGE_SECONDS = 60

_SQL_FETCH_ACTIVE_TRADES = """
SELECT id, symbol, mode, side, qty, entry_price, sl_price, tp_price,
       config_version, broker_order_id, fees, opened_at, status
FROM trades
WHERE status IN ('OPEN', 'FILLED')
  AND broker_order_id IS NOT NULL
ORDER BY opened_at ASC
"""

logger = get_logger(__name__)


def _matches_close_side(order: dict[str, Any], side: Literal["LONG", "SHORT"] | None) -> bool:
    """Validate optional child order side matches closing side without rejecting compact dicts."""
    if side is None or order.get("side") is None:
        return True
    expected = "sell" if side == "LONG" else "buy"
    return str(order["side"]).lower() == expected


def _is_sl_order(order: dict[str, Any], side: Literal["LONG", "SHORT"] | None) -> bool:
    """Return True if resting/pending order represents a stop-loss leg."""
    if not _matches_close_side(order, side):
        return False
    return (
        order.get("stop_order_type") == "stop_loss_order"
        or order.get("bracket_stop_loss_price") is not None
    )


def _is_tp_order(order: dict[str, Any], side: Literal["LONG", "SHORT"] | None) -> bool:
    """Return True if resting/pending order represents a take-profit leg."""
    if not _matches_close_side(order, side):
        return False
    return (
        order.get("stop_order_type") == "take_profit_order"
        or order.get("bracket_take_profit_price") is not None
    )


async def verify_sl_tp_present(
    broker_order_id: str,
    product_id: int,
    *,
    client: DeltaOrderClient | None = None,
    side: Literal["LONG", "SHORT"] | None = None,
    qty: int | None = None,
) -> bool | None:
    """Check whether both broker SL and TP resting/pending orders exist for product_id.

    Returns:
        True: Both SL and TP orders found.
        False: API succeeded cleanly and SL or TP is missing (naked position — halt).
        None: Client unavailable or API/HTTP error (unknown — retry up to threshold).
    """
    active_client = client if client is not None else get_default_delta_client()
    if active_client is None:
        return None

    orders = await active_client.get_open_orders(product_id)
    if orders is None:
        logger.debug(
            "sl_tp_verify_orders_unavailable",
            product_id=product_id,
            broker_order_id=broker_order_id,
            qty=qty,
        )
        return None

    has_sl = any(_is_sl_order(order, side) for order in orders)
    has_tp = any(_is_tp_order(order, side) for order in orders)
    return has_sl and has_tp


async def _handle_position_mismatch(
    detail: str,
    *,
    reason: ReasonCode = ReasonCode.POSITION_MISMATCH,
) -> None:
    """Crash-safe handler halting NORMAL -> HALTED_AUTO or logging RECOVERING/HALTED_*."""
    try:
        state = await read_current_state()
        if state.state == KillSwitchState.NORMAL:
            try:
                await transition_to_halted_auto(reason)
                logger.error("position_mismatch_halted", reason=reason.value, detail=detail)
            except InvalidTransitionError:
                logger.warning("position_mismatch_race", reason=reason.value, detail=detail)
        elif state.state == KillSwitchState.RECOVERING:
            log_reconciliation_failed(detail)
            logger.error("position_mismatch_during_recovering", detail=detail)
        else:
            logger.warning(
                "position_mismatch_already_halted",
                state=state.state,
                detail=detail,
            )
    except Exception:
        logger.error("position_mismatch_handler_failed", detail=detail, exc_info=True)


async def _record_verify_api_failure_and_maybe_halt(detail: str, **log_ctx: object) -> int:
    """Increment consecutive verify-error counter; halt once threshold reached. Return changes."""
    consecutive = await record_sl_tp_verify_api_error()
    logger.warning("sl_tp_verify_api_error", consecutive=consecutive, **log_ctx)
    if consecutive >= KILL_SL_TP_VERIFY_THRESHOLD:
        logger.error(
            "sl_tp_verify_persistent_api_failure",
            consecutive=consecutive,
            **log_ctx,
        )
        try:
            await _handle_position_mismatch(detail)
        finally:
            await reset_sl_tp_verify_counter()
        return 1
    return 0


async def reconcile_positions(
    client: DeltaOrderClient | None = None,
    *,
    now_utc: datetime | None = None,
) -> int:
    """Verify broker-vs-DB positions (ghost/orphan/size) and live SL/TP protection."""
    active_client = client if client is not None else get_default_delta_client()
    if active_client is None:
        return 0

    resolved_now = now_utc if now_utc is not None else datetime.now(UTC)
    active_rows = await fetch_all(_SQL_FETCH_ACTIVE_TRADES)

    all_trades_by_symbol: dict[str, list[dict[str, Any]]] = {}
    db_filled_qty_by_symbol: dict[str, int] = {}
    db_open_count_by_symbol: dict[str, int] = {}

    for raw in active_rows:
        trade = dict(raw)
        sym = str(trade["symbol"])
        all_trades_by_symbol.setdefault(sym, []).append(trade)
        status = str(trade.get("status", "FILLED"))
        if status == "FILLED":
            db_filled_qty_by_symbol[sym] = db_filled_qty_by_symbol.get(sym, 0) + int(trade["qty"])
        elif status == "OPEN":
            db_open_count_by_symbol[sym] = db_open_count_by_symbol.get(sym, 0) + 1

    changes = 0
    for symbol, product in PRODUCT_REGISTRY.items():
        if is_symbol_disabled(symbol):
            continue

        symbol_trades = all_trades_by_symbol.get(symbol, [])
        db_filled_qty = db_filled_qty_by_symbol.get(symbol, 0)
        db_open_count = db_open_count_by_symbol.get(symbol, 0)

        pos = await poll_position(product.product_id, client=active_client)
        if pos is None:
            if db_filled_qty > 0:
                changes += await _record_verify_api_failure_and_maybe_halt(
                    f"position_poll_persistent_failure:{symbol}",
                    symbol=symbol,
                )
            else:
                logger.debug("position_poll_failed_no_trades", symbol=symbol)
            continue

        broker_size = abs(int(float(pos.get("size", 0))))

        # Ghost position: broker holds contracts while DB has neither FILLED nor OPEN rows.
        if broker_size > 0 and db_filled_qty == 0 and db_open_count == 0:
            logger.error("ghost_position", symbol=symbol, broker_size=broker_size)
            await _handle_position_mismatch(f"ghost_position:{symbol}:size={broker_size}")
            changes += 1
            continue

        # No open position anywhere on broker or DB FILLED rows.
        if broker_size == 0 and db_filled_qty == 0:
            continue

        # Orphan DB row: DB expects FILLED position, broker is already flat.
        if broker_size == 0 and db_filled_qty > 0:
            for trade in symbol_trades:
                if str(trade.get("status", "FILLED")) != "FILLED":
                    continue
                if await close_filled_trade_from_fills(trade, product, active_client):
                    changes += 1
            continue

        # Size mismatch between aggregated FILLED qty and broker position size.
        if broker_size != db_filled_qty and not (db_open_count > 0 and db_filled_qty == 0):
            logger.error(
                "position_size_mismatch",
                symbol=symbol,
                db_qty=db_filled_qty,
                broker_qty=broker_size,
                db_open_count=db_open_count,
            )
            await _handle_position_mismatch(
                f"size_mismatch:{symbol}:db={db_filled_qty}:broker={broker_size}"
            )
            changes += 1
            continue

        # Matched live position: verify SL + TP legs exist for each eligible FILLED trade.
        if db_filled_qty > 0:
            for trade in symbol_trades:
                if str(trade.get("status", "FILLED")) != "FILLED":
                    continue
                opened_at = cast(datetime, trade["opened_at"])
                age_sec = (resolved_now - opened_at).total_seconds()
                if age_sec < MIN_SL_TP_VERIFY_AGE_SECONDS:
                    logger.debug(
                        "sl_tp_verify_skipped_recent_fill",
                        symbol=symbol,
                        trade_id=int(trade["id"]),
                        age_sec=age_sec,
                    )
                    continue

                trade_side = cast(Literal["LONG", "SHORT"], str(trade["side"]))
                verify = await verify_sl_tp_present(
                    str(trade["broker_order_id"]),
                    product.product_id,
                    client=active_client,
                    side=trade_side,
                    qty=int(trade["qty"]),
                )

                if verify is True:
                    await record_sl_tp_verify_success()
                elif verify is False:
                    logger.error(
                        "broker_sl_tp_missing_confirmed",
                        symbol=symbol,
                        trade_id=int(trade["id"]),
                    )
                    await _handle_position_mismatch(f"sl_tp_missing:{symbol}")
                    await reset_sl_tp_verify_counter()
                    changes += 1
                    break
                else:
                    changes += await _record_verify_api_failure_and_maybe_halt(
                        f"sl_tp_verify_api_down:{symbol}",
                        symbol=symbol,
                        trade_id=int(trade["id"]),
                    )

    return changes
