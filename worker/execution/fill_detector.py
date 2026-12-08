"""Delta Exchange India REST order-fill detector and position reconciler.

Polls OPEN and FILLED trades every 30s from APScheduler:
- Handles full IOC fills, partial IOC fills (Delta state='cancelled' with unfilled < size),
  zero-fill cancellations, fast IOC entry + immediate SL/TP exit in a single poll, and
  standard FILLED -> CLOSED transitions using /v2/positions and /v2/fills.
- Persists GROSS realized_pnl (INR) and total fees (INR, quantized 0.0001) separately per
  worker/risk/portfolio_risk.py contract (never double-counts fees).
- Read-only GET failures return None / warn without incrementing KILL_API_ERRORS.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal, cast

from shared.constants.risk_limits import USDT_INR_RATE
from shared.logging_config import get_logger
from worker.db import execute, fetch_all
from worker.execution.delta_orders import DeltaOrderClient, get_default_delta_client
from worker.risk.startup_products import PRODUCT_REGISTRY

__all__ = [
    "RECONCILE_INTERVAL_SECONDS",
    "compute_realized_pnl",
    "compute_total_fees",
    "poll_closing_fills",
    "poll_order_status",
    "poll_position",
    "reconcile_orders_and_positions",
]

RECONCILE_INTERVAL_SECONDS = 30
_PNL_QUANT = Decimal("0.01")
_FEE_QUANT = Decimal("0.0001")
_ZERO = Decimal("0")

_SQL_FETCH_OPEN_TRADES = """
SELECT id, client_order_id, symbol, mode, side, qty, entry_price, sl_price, tp_price,
       broker_order_id, fees, opened_at
FROM trades
WHERE status = 'OPEN'
  AND broker_order_id IS NOT NULL
ORDER BY opened_at ASC
"""

_SQL_FETCH_FILLED_TRADES = """
SELECT id, client_order_id, symbol, mode, side, qty, entry_price, sl_price, tp_price,
       broker_order_id, fees, opened_at
FROM trades
WHERE status = 'FILLED'
  AND broker_order_id IS NOT NULL
ORDER BY opened_at ASC
"""

_SQL_MARK_FILLED = """
UPDATE trades
SET status = 'FILLED',
    qty = $1,
    entry_price = $2,
    fees = $3
WHERE id = $4
  AND status = 'OPEN'
"""

_SQL_MARK_CANCELLED = """
UPDATE trades
SET status = 'CANCELLED'
WHERE id = $1
  AND status = 'OPEN'
"""

_SQL_MARK_CLOSED_FROM_OPEN = """
UPDATE trades
SET status = 'CLOSED',
    qty = $1,
    entry_price = $2,
    realized_pnl = $3,
    fees = $4,
    closed_at = $5
WHERE id = $6
  AND status = 'OPEN'
"""

_SQL_MARK_CLOSED_FROM_FILLED = """
UPDATE trades
SET status = 'CLOSED',
    realized_pnl = $1,
    fees = $2,
    closed_at = $3
WHERE id = $4
  AND status = 'FILLED'
"""

logger = get_logger(__name__)


def _to_decimal(val: object, default: Decimal = _ZERO) -> Decimal:
    """Parse numeric field into Decimal safely."""
    if val is None:
        return default
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError):
        return default


def _parse_fill_timestamp(raw: object, fallback: datetime) -> datetime:
    """Parse ISO string or epoch us/ms/s fill timestamp into UTC datetime."""
    if isinstance(raw, datetime):
        return raw.astimezone(UTC) if raw.tzinfo is not None else raw.replace(tzinfo=UTC)
    if isinstance(raw, int | float) or (isinstance(raw, str) and raw.strip().isdigit()):
        num = int(str(raw).strip())
        if num > 10_000_000_000_000:
            return datetime.fromtimestamp(num / 1_000_000, tz=UTC)
        if num > 10_000_000_000:
            return datetime.fromtimestamp(num / 1_000, tz=UTC)
        return datetime.fromtimestamp(num, tz=UTC)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            return (
                parsed.astimezone(UTC) if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
            )
        except ValueError:
            pass
    return fallback


def _extract_new_position_size(fill: dict[str, Any]) -> Decimal | None:
    """Extract signed post-fill position size from Delta meta_data.new_position."""
    meta = fill.get("meta_data")
    if not isinstance(meta, dict):
        return None
    new_pos = meta.get("new_position")
    if isinstance(new_pos, dict):
        size_val = new_pos.get("size")
        return _to_decimal(size_val) if size_val is not None else None
    if new_pos is not None:
        return _to_decimal(new_pos)
    return None


def _extract_fill_fee_usd(fill: dict[str, Any]) -> Decimal:
    """Extract non-negative fee/commission in USD from order or fill payload."""
    for key in ("paid_commission", "commission", "fee"):
        if fill.get(key) is not None:
            return abs(_to_decimal(fill[key]))
    return _ZERO


def _valid_bracket_entry(
    side: Literal["LONG", "SHORT"],
    entry: Decimal,
    sl: Decimal,
    tp: Decimal,
) -> bool:
    """Preserve db chk_trades_bracket_geometry invariant before updating entry_price."""
    if entry <= _ZERO:
        return False
    if side == "LONG":
        return sl < entry < tp
    return tp < entry < sl


def compute_realized_pnl(
    entry_price: Decimal,
    exit_price: Decimal,
    qty: int,
    contract_value: Decimal,
    side: Literal["LONG", "SHORT"],
    usdt_inr: Decimal = USDT_INR_RATE,
) -> Decimal:
    """Compute GROSS realized PnL in INR (before fees) quantized to 0.01."""
    direction = Decimal("1") if side == "LONG" else Decimal("-1")
    gross = (exit_price - entry_price) * Decimal(qty) * contract_value * direction * usdt_inr
    return gross.quantize(_PNL_QUANT, rounding=ROUND_HALF_UP)


def compute_total_fees(
    entry_paid_comm_usd: Decimal,
    closing_comm_usd: Decimal,
    usdt_inr: Decimal = USDT_INR_RATE,
) -> Decimal:
    """Compute total entry + closing fees in INR quantized to 0.0001 (NUMERIC(15,4))."""
    total_inr = (abs(entry_paid_comm_usd) + abs(closing_comm_usd)) * usdt_inr
    return total_inr.quantize(_FEE_QUANT, rounding=ROUND_HALF_UP)


async def poll_order_status(
    broker_order_id: str,
    *,
    client: DeltaOrderClient | None = None,
) -> dict[str, Any] | None:
    """Fetch order state from Delta GET /v2/orders/{id}, or None on client/API error."""
    active_client = client if client is not None else get_default_delta_client()
    if active_client is None:
        return None
    return await active_client.get_order(broker_order_id)


async def poll_position(
    product_id: int,
    *,
    client: DeltaOrderClient | None = None,
) -> dict[str, Any] | None:
    """Fetch Delta /v2/positions snapshot: dict when open, {} when flat, None on API error."""
    active_client = client if client is not None else get_default_delta_client()
    if active_client is None:
        return None
    return await active_client.get_position(product_id)


def _filter_closing_fills(
    fills: list[dict[str, Any]],
    *,
    entry_qty: int,
    broker_order_id: str | None = None,
) -> list[dict[str, Any]]:
    """Identify closing fills ordered oldest-first where |meta_data.new_position| decreases."""
    if not fills:
        return []
    ordered = sorted(
        fills,
        key=lambda f: (str(f.get("created_at", "")), str(f.get("id", ""))),
    )

    entry_idx = 0
    if broker_order_id is not None:
        for idx, item in enumerate(ordered):
            if str(item.get("order_id", "")) == broker_order_id:
                entry_idx = idx
                break

    entry_fill = ordered[entry_idx]
    entry_pos_size = _extract_new_position_size(entry_fill)
    prev_abs = abs(entry_pos_size) if entry_pos_size is not None else Decimal(entry_qty)

    closing: list[dict[str, Any]] = []
    for item in ordered[entry_idx + 1 :]:
        np_size = _extract_new_position_size(item)
        if np_size is None:
            continue
        curr_abs = abs(np_size)
        if curr_abs < prev_abs:
            closing.append(item)
            prev_abs = curr_abs
            if curr_abs == _ZERO:
                break
    return closing


async def poll_closing_fills(
    product_id: int,
    opened_at: datetime,
    *,
    client: DeltaOrderClient | None = None,
    entry_qty: int = 0,
    broker_order_id: str | None = None,
) -> list[dict[str, Any]]:
    """Query GET /v2/fills with us -> ms -> unfiltered fallback and return closing fills."""
    active_client = client if client is not None else get_default_delta_client()
    if active_client is None:
        return []

    start_us = int(opened_at.timestamp() * 1_000_000)
    raw_fills = await active_client.get_fills(product_id, start_time_us=start_us)
    if raw_fills is None:
        return []

    unit_used = "microseconds"
    if not raw_fills:
        start_ms = int(opened_at.timestamp() * 1000)
        ms_fills = await active_client.get_fills(product_id, start_time_us=start_ms)
        if ms_fills:
            raw_fills = ms_fills
            unit_used = "milliseconds"
        elif ms_fills is not None:
            unfiltered = await active_client.get_fills(product_id, start_time_us=None)
            if unfiltered:
                raw_fills = [
                    f
                    for f in unfiltered
                    if _parse_fill_timestamp(f.get("created_at"), opened_at) >= opened_at
                ]
                unit_used = "unfiltered_python_filter"

    if raw_fills:
        logger.debug("fills_query_unit_resolved", product_id=product_id, unit=unit_used)

    return _filter_closing_fills(
        raw_fills,
        entry_qty=entry_qty,
        broker_order_id=broker_order_id,
    )


def _weighted_exit_and_fees(
    closing_fills: list[dict[str, Any]],
) -> tuple[Decimal, Decimal, datetime] | None:
    """Compute volume-weighted exit price, total closing fee USD, and latest exit timestamp."""
    total_size = _ZERO
    weighted_sum = _ZERO
    closing_comm_usd = _ZERO
    latest_ts: datetime | None = None

    for fill in closing_fills:
        fill_size = abs(_to_decimal(fill.get("size"), _ZERO))
        fill_price = _to_decimal(fill.get("price"), _ZERO)
        if fill_size <= _ZERO or fill_price <= _ZERO:
            continue
        total_size += fill_size
        weighted_sum += fill_size * fill_price
        closing_comm_usd += _extract_fill_fee_usd(fill)
        ts = _parse_fill_timestamp(fill.get("created_at"), datetime.now(UTC))
        if latest_ts is None or ts > latest_ts:
            latest_ts = ts

    if total_size <= _ZERO:
        return None
    return (weighted_sum / total_size), closing_comm_usd, (latest_ts or datetime.now(UTC))


async def _reconcile_open_trade(
    trade: dict[str, Any],
    active_client: DeltaOrderClient,
) -> int:
    """Reconcile a single OPEN trade row; return 1 if updated, 0 otherwise."""
    trade_id = int(trade["id"])
    symbol = str(trade["symbol"])
    product = PRODUCT_REGISTRY.get(symbol)
    if product is None:
        logger.warning("reconcile_product_missing", symbol=symbol, trade_id=trade_id)
        return 0

    broker_order_id = str(trade["broker_order_id"])
    order = await poll_order_status(broker_order_id, client=active_client)
    if order is None:
        return 0

    raw_state = str(order.get("state", "")).lower()
    size = int(float(order.get("size") or trade["qty"]))
    unfilled = int(float(order.get("unfilled_size") or 0))
    filled_qty = max(0, size - unfilled)

    if raw_state == "cancelled" and filled_qty == 0:
        await execute(_SQL_MARK_CANCELLED, trade_id)
        logger.info("trade_cancelled", trade_id=trade_id, symbol=symbol, order_id=broker_order_id)
        return 1

    is_filled = raw_state == "closed" or (raw_state == "cancelled" and filled_qty > 0)
    if not is_filled or filled_qty <= 0:
        return 0

    side = cast(Literal["LONG", "SHORT"], str(trade["side"]))
    db_entry = _to_decimal(trade["entry_price"])
    avg_fill = _to_decimal(order.get("average_fill_price"), _ZERO)
    resolved_entry = (
        avg_fill
        if avg_fill > _ZERO
        and _valid_bracket_entry(
            side,
            avg_fill,
            _to_decimal(trade["sl_price"]),
            _to_decimal(trade["tp_price"]),
        )
        else db_entry
    )
    entry_comm_usd = _extract_fill_fee_usd(order)
    opened_at = cast(datetime, trade["opened_at"])
    entry_ts = _parse_fill_timestamp(order.get("updated_at") or order.get("created_at"), opened_at)

    pos = await poll_position(product.product_id, client=active_client)
    if pos == {}:
        closing_fills = await poll_closing_fills(
            product.product_id,
            opened_at,
            client=active_client,
            entry_qty=filled_qty,
            broker_order_id=broker_order_id,
        )
        summary = _weighted_exit_and_fees(closing_fills)
        if summary is not None:
            exit_price, closing_comm_usd, exit_ts = summary
            gross_pnl_inr = compute_realized_pnl(
                resolved_entry, exit_price, filled_qty, product.contract_value, side
            )
            fees_inr = compute_total_fees(entry_comm_usd, closing_comm_usd)
            closed_at = exit_ts if exit_ts >= opened_at else datetime.now(UTC)
            outcome = "TP" if gross_pnl_inr > _ZERO else "SL"
            duration_sec = max(0, int((exit_ts - entry_ts).total_seconds()))

            await execute(
                _SQL_MARK_CLOSED_FROM_OPEN,
                filled_qty,
                resolved_entry,
                gross_pnl_inr,
                fees_inr,
                closed_at,
                trade_id,
            )
            logger.info(
                "trade_filled_fast",
                symbol=symbol,
                qty=filled_qty,
                entry_price=str(resolved_entry),
                fill_ts=entry_ts.isoformat(),
            )
            logger.info(
                "trade_closed_fast",
                symbol=symbol,
                exit_price=str(exit_price),
                realized_pnl=str(gross_pnl_inr),
                outcome=outcome,
                duration_sec=duration_sec,
            )
            return 1

    entry_fees_inr = compute_total_fees(entry_comm_usd, _ZERO)
    await execute(_SQL_MARK_FILLED, filled_qty, resolved_entry, entry_fees_inr, trade_id)
    event_name = "trade_partially_filled" if filled_qty < size else "trade_filled"
    logger.info(
        event_name,
        trade_id=trade_id,
        symbol=symbol,
        order_id=broker_order_id,
        qty=filled_qty,
        entry_price=str(resolved_entry),
    )
    return 1


async def _reconcile_filled_trade(
    trade: dict[str, Any],
    active_client: DeltaOrderClient,
) -> int:
    """Reconcile a single FILLED trade against /v2/positions and closing /v2/fills."""
    trade_id = int(trade["id"])
    symbol = str(trade["symbol"])
    product = PRODUCT_REGISTRY.get(symbol)
    if product is None:
        logger.warning("reconcile_product_missing", symbol=symbol, trade_id=trade_id)
        return 0

    pos = await poll_position(product.product_id, client=active_client)
    if pos is None or pos != {}:
        return 0

    qty = int(trade["qty"])
    opened_at = cast(datetime, trade["opened_at"])
    closing_fills = await poll_closing_fills(
        product.product_id,
        opened_at,
        client=active_client,
        entry_qty=qty,
        broker_order_id=str(trade["broker_order_id"]),
    )
    summary = _weighted_exit_and_fees(closing_fills)
    if summary is None:
        logger.warning("reconcile_closing_fills_missing", symbol=symbol, trade_id=trade_id)
        return 0

    exit_price, closing_comm_usd, exit_ts = summary
    side = cast(Literal["LONG", "SHORT"], str(trade["side"]))
    entry_price = _to_decimal(trade["entry_price"])
    gross_pnl_inr = compute_realized_pnl(entry_price, exit_price, qty, product.contract_value, side)

    existing_fees_inr = _to_decimal(trade.get("fees"), _ZERO)
    total_fees_inr = (existing_fees_inr + compute_total_fees(_ZERO, closing_comm_usd)).quantize(
        _FEE_QUANT, rounding=ROUND_HALF_UP
    )
    closed_at = exit_ts if exit_ts >= opened_at else datetime.now(UTC)

    await execute(
        _SQL_MARK_CLOSED_FROM_FILLED,
        gross_pnl_inr,
        total_fees_inr,
        closed_at,
        trade_id,
    )
    logger.info(
        "trade_closed",
        trade_id=trade_id,
        symbol=symbol,
        exit_price=str(exit_price),
        realized_pnl=str(gross_pnl_inr),
        fees=str(total_fees_inr),
    )
    return 1


async def reconcile_orders_and_positions(
    client: DeltaOrderClient | None = None,
) -> int:
    """Reconcile OPEN -> FILLED/CANCELLED/CLOSED and FILLED -> CLOSED trades via Delta REST."""
    active_client = client if client is not None else get_default_delta_client()
    if active_client is None:
        return 0

    updated = 0
    open_rows = await fetch_all(_SQL_FETCH_OPEN_TRADES)
    for row in open_rows:
        updated += await _reconcile_open_trade(dict(row), active_client)

    filled_rows = await fetch_all(_SQL_FETCH_FILLED_TRADES)
    for row in filled_rows:
        updated += await _reconcile_filled_trade(dict(row), active_client)

    return updated
