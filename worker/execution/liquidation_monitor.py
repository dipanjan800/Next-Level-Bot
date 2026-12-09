"""Liquidation proximity monitor and reduce-only emergency close guard (10s job).

Polls /v2/positions/margined (liquidation_price) + /v2/tickers/{symbol} (mark_price)
only when DB holds FILLED positions (zero API calls when flat):
- 5% <= distance: SAFE
- 2% <= distance < 5%: WARN log + memory_events(WARN) audit (no close)
- distance < 2%: emergency market close (reduce_only=True, zero retries) FIRST,
  then residual order cleanup via DELETE /v2/orders/all AFTER, plus HALTED_AUTO.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import (
    LIQUIDATION_DANGER_DISTANCE_PCT,
    LIQUIDATION_MONITOR_INTERVAL_SECONDS,
    LIQUIDATION_WARN_DISTANCE_PCT,
)
from shared.logging_config import get_logger
from worker.db import execute, fetch_all
from worker.execution.delta_orders import DeltaOrderClient, get_default_delta_client
from worker.execution.idempotency import compute_emergency_close_id
from worker.execution.models import BracketExecutionError
from worker.execution.position_verifier import _handle_position_mismatch
from worker.risk.models import ProductInfo
from worker.risk.startup_products import PRODUCT_REGISTRY, is_symbol_disabled

__all__ = [
    "LIQUIDATION_MONITOR_INTERVAL_SECONDS",
    "check_liquidation_proximity",
    "compute_liquidation_distance",
    "emergency_close_position",
    "monitor_liquidations",
]

ProximityLevel = Literal["SAFE", "WARN", "DANGER"]

_SQL_FETCH_FILLED_POSITIONS = """
SELECT id, symbol, mode, side, qty, entry_price, broker_order_id, opened_at
FROM trades
WHERE status = 'FILLED'
"""

_SQL_INSERT_MEMORY_EVENT = """
INSERT INTO memory_events (event_type, severity, code, payload_json, ts_utc)
VALUES ($1, $2, $3, $4::jsonb, $5)
"""

logger = get_logger(__name__)


def compute_liquidation_distance(
    mark_price: Decimal,
    liquidation_price: Decimal,
    side: Literal["LONG", "SHORT"],
) -> Decimal:
    """Compute fractional mark-price distance to liquidation for LONG or SHORT positions."""
    if mark_price <= 0:
        return Decimal("0")
    if side == "LONG":
        return (mark_price - liquidation_price) / mark_price
    return (liquidation_price - mark_price) / mark_price


def check_liquidation_proximity(
    mark_price: Decimal,
    liquidation_price: Decimal,
    side: Literal["LONG", "SHORT"],
) -> tuple[Decimal, ProximityLevel]:
    """Classify mark vs liquidation distance as SAFE, WARN (< 5%), or DANGER (< 2%)."""
    dist = compute_liquidation_distance(mark_price, liquidation_price, side)
    if dist <= Decimal("0") or dist < LIQUIDATION_DANGER_DISTANCE_PCT:
        return dist, "DANGER"
    if dist < LIQUIDATION_WARN_DISTANCE_PCT:
        return dist, "WARN"
    return dist, "SAFE"


async def _write_memory_event(
    event_type: str,
    severity: Literal["INFO", "WARN", "ERROR"],
    code: ReasonCode,
    payload: dict[str, object],
) -> None:
    """Persist fail-soft audit event to memory_events without blocking execution flow."""
    try:
        await execute(
            _SQL_INSERT_MEMORY_EVENT,
            event_type,
            severity,
            code.value,
            json.dumps(payload),
            datetime.now(UTC),
        )
    except Exception:
        logger.warning("memory_event_write_failed", event_type=event_type, exc_info=True)


async def emergency_close_position(
    trade: Mapping[str, Any],
    product: ProductInfo,
    client: DeltaOrderClient,
    broker_size: int,
    *,
    distance_pct: Decimal | None = None,
) -> bool:
    """POST reduce-only market close FIRST, then clean up child orders and halt."""
    symbol = str(trade["symbol"])
    if broker_size <= 0:
        logger.warning("emergency_close_skipped_zero_size", symbol=symbol)
        return True

    trade_side = str(trade["side"])
    close_side: Literal["buy", "sell"] = "sell" if trade_side == "LONG" else "buy"
    timestamp_iso = datetime.now(UTC).isoformat()
    close_id = compute_emergency_close_id(symbol, timestamp_iso)

    try:
        result = await client.place_market_close_order(
            product_id=product.product_id,
            close_side=close_side,
            qty=broker_size,
            client_order_id=close_id,
            symbol=symbol,
        )
        logger.critical(
            "emergency_close_triggered",
            symbol=symbol,
            broker_size=broker_size,
            close_side=close_side,
            broker_order_id=result.broker_order_id,
            reason_code=ReasonCode.LIQUIDATION_PROXIMITY_WARN.value,
        )

        payload: dict[str, object] = {
            "symbol": symbol,
            "broker_size": broker_size,
            "close_side": close_side,
            "close_success": True,
        }
        if distance_pct is not None:
            payload["distance_pct"] = str(distance_pct)
        await _write_memory_event(
            "liquidation_emergency_close",
            "ERROR",
            ReasonCode.LIQUIDATION_PROXIMITY_WARN,
            payload,
        )

        try:
            await client.cancel_all_product_orders(product.product_id)
        except Exception:
            logger.warning("cancel_residual_failed", symbol=symbol, exc_info=True)

        await _handle_position_mismatch(
            f"liquidation_emergency_close:{symbol}",
            reason=ReasonCode.LIQUIDATION_PROXIMITY_WARN,
        )
        return True

    except BracketExecutionError as exc:
        logger.critical(
            "emergency_close_failed",
            symbol=symbol,
            broker_size=broker_size,
            reason=exc.reason,
            http_status=exc.http_status,
            delta_error=exc.delta_error,
            exc_info=True,
        )
        fail_payload: dict[str, object] = {
            "symbol": symbol,
            "broker_size": broker_size,
            "reason": exc.reason,
            "http_status": exc.http_status,
            "close_success": False,
        }
        if distance_pct is not None:
            fail_payload["distance_pct"] = str(distance_pct)
        await _write_memory_event(
            "liquidation_emergency_close_failed",
            "ERROR",
            ReasonCode.POSITION_MISMATCH,
            fail_payload,
        )
        await _handle_position_mismatch(
            f"liquidation_close_failed:{symbol}",
            reason=ReasonCode.POSITION_MISMATCH,
        )
        return False

    except Exception as exc:
        logger.critical(
            "emergency_close_unexpected_error",
            symbol=symbol,
            error_type=type(exc).__name__,
            exc_info=True,
        )
        await _handle_position_mismatch(
            f"liquidation_close_error:{symbol}",
            reason=ReasonCode.POSITION_MISMATCH,
        )
        return False


def _match_margined_position(
    margined: list[dict[str, Any]],
    product_id: int,
) -> dict[str, Any] | None:
    """Return matching margined position row for product_id or None."""
    for pos in margined:
        try:
            if int(pos.get("product_id", 0)) == product_id:
                return pos
        except (TypeError, ValueError):
            continue
    return None


async def monitor_liquidations(client: DeltaOrderClient | None = None) -> int:
    """Scan open FILLED trades against margined liquidation prices every 10s."""
    active_client = client if client is not None else get_default_delta_client()
    if active_client is None:
        return 0

    rows = await fetch_all(_SQL_FETCH_FILLED_POSITIONS)
    if not rows:
        return 0

    trades_by_symbol: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        trade = dict(row)
        trades_by_symbol.setdefault(str(trade["symbol"]), []).append(trade)

    events = 0
    for symbol, symbol_trades in trades_by_symbol.items():
        product = PRODUCT_REGISTRY.get(symbol)
        if product is None:
            logger.debug("liquidation_monitor_product_missing", symbol=symbol)
            continue
        if is_symbol_disabled(symbol):
            continue

        margined = await active_client.get_margined_positions(product.product_id)
        if margined is None:
            logger.warning("liquidation_monitor_positions_failed", symbol=symbol)
            continue

        pos = _match_margined_position(margined, product.product_id)
        if pos is None:
            continue

        try:
            liq_price = Decimal(str(pos.get("liquidation_price", "0")))
        except (InvalidOperation, ValueError):
            continue
        if liq_price <= 0:
            logger.debug("liquidation_price_zero_or_missing", symbol=symbol)
            continue

        mark = await active_client.get_mark_price(symbol)
        if mark is None or mark <= 0:
            logger.warning("mark_price_unavailable", symbol=symbol)
            continue

        try:
            broker_size_signed = int(float(pos.get("size", 0)))
        except (TypeError, ValueError):
            continue
        broker_size = abs(broker_size_signed)
        if broker_size == 0:
            continue

        side: Literal["LONG", "SHORT"] = "LONG" if broker_size_signed > 0 else "SHORT"
        distance, level = check_liquidation_proximity(mark, liq_price, side)

        if level == "SAFE":
            continue

        if level == "WARN":
            logger.warning(
                "LIQUIDATION_PROXIMITY_WARN",
                symbol=symbol,
                distance_pct=str(distance),
                mark_price=str(mark),
                liquidation_price=str(liq_price),
                broker_size=broker_size,
                reason_code=ReasonCode.LIQUIDATION_PROXIMITY_WARN.value,
            )
            await _write_memory_event(
                "liquidation_warn",
                "WARN",
                ReasonCode.LIQUIDATION_PROXIMITY_WARN,
                {
                    "symbol": symbol,
                    "distance_pct": str(distance),
                    "mark_price": str(mark),
                    "liquidation_price": str(liq_price),
                },
            )
            events += 1
        else:
            logger.critical(
                "LIQUIDATION_DANGER",
                symbol=symbol,
                distance_pct=str(distance),
                broker_size=broker_size,
            )
            await emergency_close_position(
                symbol_trades[0],
                product,
                active_client,
                broker_size,
                distance_pct=distance,
            )
            events += 1

    return events
