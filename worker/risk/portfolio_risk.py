"""Portfolio drawdown tracker with IST daily/weekly resets and peak-equity persistence.

Phase 10 contract (CRITICAL):
- ``trades.realized_pnl`` MUST store GROSS realized PnL (before fees).
- ``trades.fees`` stores total fees paid.
- This module computes NET PnL as ``SUM(COALESCE(realized_pnl, 0) - fees)``.
  Never write NET PnL into ``trades.realized_pnl`` or fees will be double-counted.

Drawdown checks here block new trade entries (``allowed=False``, ``should_halt=False``);
system-failure halts (``should_halt=True``) are owned by Task 8.3b.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import (
    DAILY_LOSS_PCT_MAX_DECIMAL,
    DEFAULT_EQUITY_INR,
    PORTFOLIO_DD_MAX_DECIMAL,
    WEEKLY_LOSS_PCT_MAX_DECIMAL,
)
from shared.logging_config import get_logger
from worker.db import execute, fetch_one
from worker.risk.models import PortfolioLimitVerdict, PortfolioRiskState

__all__ = [
    "IST",
    "PEAK_EQUITY_SINGLETON_ID",
    "check_portfolio_limits",
    "compute_portfolio_risk_state",
    "fail_closed_verdict",
    "get_ist_day_start_utc",
    "get_ist_week_start_utc",
]

IST = ZoneInfo("Asia/Kolkata")
PEAK_EQUITY_SINGLETON_ID = 1

_ZERO = Decimal("0")

_SQL_FETCH_PNL_WINDOWS = """
SELECT
    COALESCE(SUM(COALESCE(realized_pnl, 0) - fees), 0) AS cumulative_pnl,
    COALESCE(SUM(COALESCE(realized_pnl, 0) - fees) FILTER (WHERE closed_at >= $1), 0) AS daily_pnl,
    COALESCE(SUM(COALESCE(realized_pnl, 0) - fees) FILTER (WHERE closed_at >= $2), 0) AS weekly_pnl
FROM trades
WHERE status = 'CLOSED'
  AND closed_at IS NOT NULL
"""

_SQL_FETCH_PEAK_EQUITY = """
SELECT peak_equity_inr
FROM peak_equity
WHERE id = $1
"""

_SQL_UPDATE_PEAK_EQUITY = """
UPDATE peak_equity
SET peak_equity_inr = $1,
    updated_at = NOW()
WHERE id = $2
  AND peak_equity_inr < $1
"""

logger = get_logger(__name__)


def _ensure_utc(now_utc: datetime | None) -> datetime:
    """Resolve optional timestamp to a UTC-aware datetime, failing on naive datetimes."""
    if now_utc is None:
        return datetime.now(UTC)
    if now_utc.tzinfo is None or now_utc.utcoffset() is None:
        raise ValueError("now_utc must be timezone-aware")
    return now_utc.astimezone(UTC)


def get_ist_day_start_utc(now_utc: datetime | None = None) -> datetime:
    """Return current IST day start (00:00:00 IST) converted to UTC."""
    now_resolved = _ensure_utc(now_utc)
    now_ist = now_resolved.astimezone(IST)
    day_start_ist = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
    return day_start_ist.astimezone(UTC)


def get_ist_week_start_utc(now_utc: datetime | None = None) -> datetime:
    """Return current IST Monday 00:00:00 converted to UTC."""
    now_resolved = _ensure_utc(now_utc)
    now_ist = now_resolved.astimezone(IST)
    monday_ist = (now_ist - timedelta(days=now_ist.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return monday_ist.astimezone(UTC)


async def _fetch_pnl_windows(now_utc: datetime) -> tuple[Decimal, Decimal, Decimal]:
    """Fetch net cumulative, IST-daily, and IST-weekly realized PnL from closed trades."""
    today_utc = get_ist_day_start_utc(now_utc)
    monday_utc = get_ist_week_start_utc(now_utc)
    row = await fetch_one(_SQL_FETCH_PNL_WINDOWS, today_utc, monday_utc)
    if row is None:
        raise RuntimeError("pnl_windows_row_missing")
    return (
        Decimal(str(row["cumulative_pnl"])),
        Decimal(str(row["daily_pnl"])),
        Decimal(str(row["weekly_pnl"])),
    )


async def _fetch_peak_equity() -> Decimal | None:
    """Fetch persisted singleton peak equity; return None on DB error or missing row."""
    try:
        row = await fetch_one(_SQL_FETCH_PEAK_EQUITY, PEAK_EQUITY_SINGLETON_ID)
    except Exception:
        logger.error("peak_equity_fetch_failed", exc_info=True)
        return None
    if row is None or row["peak_equity_inr"] is None:
        return None
    return Decimal(str(row["peak_equity_inr"]))


async def _update_peak_equity(new_peak: Decimal) -> None:
    """Persist higher peak equity monotonically; fail-soft with WARNING log on error."""
    try:
        await execute(_SQL_UPDATE_PEAK_EQUITY, new_peak, PEAK_EQUITY_SINGLETON_ID)
    except Exception:
        logger.warning("peak_equity_update_failed", exc_info=True)


async def compute_portfolio_risk_state(
    starting_equity_inr: Decimal = DEFAULT_EQUITY_INR,
    now_utc: datetime | None = None,
) -> PortfolioRiskState | None:
    """Compute portfolio equity and DD metrics; return None if DB reads fail (fail-closed)."""
    if starting_equity_inr <= _ZERO:
        raise ValueError(f"starting_equity_inr must be > 0, got {starting_equity_inr}")

    effective_now = _ensure_utc(now_utc)

    try:
        cumulative_pnl, daily_pnl, weekly_pnl = await _fetch_pnl_windows(effective_now)
    except Exception:
        logger.error("pnl_fetch_failed", exc_info=True)
        return None

    stored_peak = await _fetch_peak_equity()
    if stored_peak is None:
        logger.error("peak_equity_fetch_failed")
        return None

    current_equity = starting_equity_inr + cumulative_pnl
    effective_peak = max(stored_peak, starting_equity_inr, current_equity)

    if current_equity > stored_peak:
        await _update_peak_equity(current_equity)

    cumulative_dd_pct = min(_ZERO, (current_equity - effective_peak) / effective_peak)
    daily_dd_pct = daily_pnl / starting_equity_inr
    weekly_dd_pct = weekly_pnl / starting_equity_inr

    return PortfolioRiskState(
        starting_equity_inr=starting_equity_inr,
        current_equity_inr=current_equity,
        peak_equity_inr=effective_peak,
        cumulative_pnl_inr=cumulative_pnl,
        daily_pnl_inr=daily_pnl,
        weekly_pnl_inr=weekly_pnl,
        cumulative_dd_pct=cumulative_dd_pct,
        daily_dd_pct=daily_dd_pct,
        weekly_dd_pct=weekly_dd_pct,
        computed_at=effective_now,
    )


def check_portfolio_limits(state: PortfolioRiskState) -> PortfolioLimitVerdict:
    """Enforce inclusive drawdown limits in severity order without triggering system halt."""
    if state.cumulative_dd_pct <= -PORTFOLIO_DD_MAX_DECIMAL:
        return PortfolioLimitVerdict(
            allowed=False,
            should_halt=False,
            reason_code=ReasonCode.DRAWDOWN_LIMIT_15PCT,
            detail=f"cumulative_dd={state.cumulative_dd_pct}",
            state=state,
        )
    if state.weekly_dd_pct <= -WEEKLY_LOSS_PCT_MAX_DECIMAL:
        return PortfolioLimitVerdict(
            allowed=False,
            should_halt=False,
            reason_code=ReasonCode.WEEKLY_LOSS_5PCT,
            detail=f"weekly_dd={state.weekly_dd_pct}",
            state=state,
        )
    if state.daily_dd_pct <= -DAILY_LOSS_PCT_MAX_DECIMAL:
        return PortfolioLimitVerdict(
            allowed=False,
            should_halt=False,
            reason_code=ReasonCode.DAILY_LOSS_2PCT,
            detail=f"daily_dd={state.daily_dd_pct}",
            state=state,
        )
    return PortfolioLimitVerdict(
        allowed=True,
        should_halt=False,
        reason_code=None,
        detail="within_limits",
        state=state,
    )


def fail_closed_verdict(detail: str) -> PortfolioLimitVerdict:
    """Return fail-closed block verdict when portfolio state cannot be fetched from DB."""
    return PortfolioLimitVerdict(
        allowed=False,
        should_halt=False,
        reason_code=ReasonCode.RISK_LIMIT_EXCEEDED,
        detail=detail,
        state=None,
    )
