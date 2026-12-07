"""Unit tests for Task 8.3a portfolio drawdown tracker and IST window resets."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest

from shared.constants.reason_codes import ReasonCode
from worker.risk.models import PortfolioRiskState
from worker.risk.portfolio_risk import (
    check_portfolio_limits,
    compute_portfolio_risk_state,
    fail_closed_verdict,
    get_ist_day_start_utc,
    get_ist_week_start_utc,
)

pytestmark = pytest.mark.unit


def _pnl_row(
    cumulative: str = "0",
    daily: str = "0",
    weekly: str = "0",
) -> dict[str, Decimal]:
    return {
        "cumulative_pnl": Decimal(cumulative),
        "daily_pnl": Decimal(daily),
        "weekly_pnl": Decimal(weekly),
    }


def _peak_row(peak: str = "10000") -> dict[str, Decimal]:
    return {"peak_equity_inr": Decimal(peak)}


def _state(
    *,
    starting: str = "10000",
    current: str = "10000",
    peak: str = "10000",
    cumulative_pnl: str = "0",
    daily_pnl: str = "0",
    weekly_pnl: str = "0",
    cumulative_dd_pct: str = "0",
    daily_dd_pct: str = "0",
    weekly_dd_pct: str = "0",
) -> PortfolioRiskState:
    return PortfolioRiskState(
        starting_equity_inr=Decimal(starting),
        current_equity_inr=Decimal(current),
        peak_equity_inr=Decimal(peak),
        cumulative_pnl_inr=Decimal(cumulative_pnl),
        daily_pnl_inr=Decimal(daily_pnl),
        weekly_pnl_inr=Decimal(weekly_pnl),
        cumulative_dd_pct=Decimal(cumulative_dd_pct),
        daily_dd_pct=Decimal(daily_dd_pct),
        weekly_dd_pct=Decimal(weekly_dd_pct),
        computed_at=datetime(2026, 12, 7, 12, 0, tzinfo=UTC),
    )


def test_ist_day_start_returns_previous_day_18_30_utc() -> None:
    """2026-12-07 03:00Z (08:30 IST) maps to 2026-12-06 18:30Z; 18:30Z starts next IST day."""
    morning_ist_in_utc = datetime(2026, 12, 7, 3, 0, 0, tzinfo=UTC)
    assert get_ist_day_start_utc(morning_ist_in_utc) == datetime(2026, 12, 6, 18, 30, 0, tzinfo=UTC)

    just_after_ist_midnight = datetime(2026, 12, 7, 18, 30, 0, tzinfo=UTC)
    assert get_ist_day_start_utc(just_after_ist_midnight) == datetime(
        2026, 12, 7, 18, 30, 0, tzinfo=UTC
    )


def test_ist_week_start_returns_monday_of_current_week() -> None:
    """Wednesday and Sunday IST both roll back to current week's Monday 00:00 IST."""
    # Wednesday 2026-12-09 03:00Z (08:30 IST) -> Monday 2026-12-07 00:00 IST = 2026-12-06 18:30Z
    wednesday_utc = datetime(2026, 12, 9, 3, 0, 0, tzinfo=UTC)
    assert get_ist_week_start_utc(wednesday_utc) == datetime(2026, 12, 6, 18, 30, 0, tzinfo=UTC)

    # Sunday 2026-12-13 18:00Z (23:30 IST) -> Monday 2026-12-07 00:00 IST = 2026-12-06 18:30Z
    sunday_utc = datetime(2026, 12, 13, 18, 0, 0, tzinfo=UTC)
    assert get_ist_week_start_utc(sunday_utc) == datetime(2026, 12, 6, 18, 30, 0, tzinfo=UTC)


def test_naive_datetime_rejected() -> None:
    """Timezone-naive datetimes fail loudly instead of silently shifting by local offset."""
    naive = datetime(2026, 12, 7, 3, 0, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        get_ist_day_start_utc(naive)
    with pytest.raises(ValueError, match="timezone-aware"):
        get_ist_week_start_utc(naive)


async def test_no_trades_returns_zero_state() -> None:
    """Zero closed trades keeps equity at start and all drawdowns at 0."""
    mock_fetch = AsyncMock(side_effect=[_pnl_row(), _peak_row("10000")])
    mock_exec = AsyncMock()
    now = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)

    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec),
    ):
        state = await compute_portfolio_risk_state(now_utc=now)

    assert state is not None
    assert state.current_equity_inr == Decimal("10000")
    assert state.peak_equity_inr == Decimal("10000")
    assert state.cumulative_dd_pct == Decimal("0")
    assert state.daily_dd_pct == Decimal("0")
    assert state.weekly_dd_pct == Decimal("0")
    mock_exec.assert_not_awaited()


async def test_profit_increases_current_equity_and_updates_peak() -> None:
    """Profit raising current equity above stored peak updates peak_equity and caps DD at 0."""
    mock_fetch = AsyncMock(side_effect=[_pnl_row("2000", "500", "2000"), _peak_row("10000")])
    mock_exec = AsyncMock(return_value="UPDATE 1")

    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec),
    ):
        state = await compute_portfolio_risk_state()

    assert state is not None
    assert state.current_equity_inr == Decimal("12000")
    assert state.peak_equity_inr == Decimal("12000")
    assert state.cumulative_dd_pct == Decimal("0")
    mock_exec.assert_awaited_once()
    assert mock_exec.call_args.args[1] == Decimal("12000")


async def test_drawdown_from_peak_negative() -> None:
    """Peak of 12000 falling to 10200 yields -0.15 cumulative DD even above starting capital."""
    mock_fetch = AsyncMock(side_effect=[_pnl_row("200", "-1800", "-1800"), _peak_row("12000")])
    mock_exec = AsyncMock()

    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec),
    ):
        state = await compute_portfolio_risk_state()

    assert state is not None
    assert state.current_equity_inr == Decimal("10200")
    assert state.peak_equity_inr == Decimal("12000")
    assert state.cumulative_dd_pct == Decimal("-0.15")
    mock_exec.assert_not_awaited()


async def test_current_at_all_time_high_zero_dd() -> None:
    """Equal current and stored peak keeps cumulative_dd_pct at 0 and skips DB update."""
    mock_fetch = AsyncMock(side_effect=[_pnl_row("2000", "0", "0"), _peak_row("12000")])
    mock_exec = AsyncMock()

    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec),
    ):
        state = await compute_portfolio_risk_state()

    assert state is not None
    assert state.cumulative_dd_pct == Decimal("0")
    mock_exec.assert_not_awaited()


async def test_sql_subtracts_fees_and_filters_closed_only() -> None:
    """SQL query subtracts fees from gross realized_pnl on CLOSED rows and propagates net total."""
    mock_fetch = AsyncMock(side_effect=[_pnl_row("90", "90", "90"), _peak_row("10000")])
    mock_exec = AsyncMock(return_value="UPDATE 1")

    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec),
    ):
        state = await compute_portfolio_risk_state()

    assert state is not None
    assert state.cumulative_pnl_inr == Decimal("90")
    assert state.current_equity_inr == Decimal("10090")
    pnl_sql = mock_fetch.call_args_list[0].args[0]
    assert "COALESCE(realized_pnl, 0) - fees" in pnl_sql
    assert "status = 'CLOSED'" in pnl_sql
    assert "closed_at IS NOT NULL" in pnl_sql


def test_cumulative_dd_exactly_15pct_blocks() -> None:
    """Inclusive boundary: equity=8500 (-0.15 DD) blocks with should_halt=False."""
    verdict = check_portfolio_limits(
        _state(current="8500", cumulative_pnl="-1500", cumulative_dd_pct="-0.15")
    )
    assert verdict.allowed is False
    assert verdict.should_halt is False
    assert verdict.reason_code == ReasonCode.DRAWDOWN_LIMIT_15PCT


def test_cumulative_dd_15_01pct_blocks() -> None:
    """Equity below 8500 (-0.1501 DD) blocks with DRAWDOWN_LIMIT_15PCT."""
    verdict = check_portfolio_limits(
        _state(current="8499", cumulative_pnl="-1501", cumulative_dd_pct="-0.1501")
    )
    assert verdict.allowed is False
    assert verdict.should_halt is False
    assert verdict.reason_code == ReasonCode.DRAWDOWN_LIMIT_15PCT


def test_cumulative_dd_14_99pct_passes() -> None:
    """Equity=8501 (-0.1499 DD) passes when daily and weekly limits also pass."""
    verdict = check_portfolio_limits(
        _state(current="8501", cumulative_pnl="-1499", cumulative_dd_pct="-0.1499")
    )
    assert verdict.allowed is True
    assert verdict.should_halt is False
    assert verdict.reason_code is None


def test_daily_loss_exactly_2pct_blocks() -> None:
    """Daily DD at -0.02 blocks with DAILY_LOSS_2PCT; -0.0199 passes."""
    blocked = check_portfolio_limits(_state(daily_pnl="-200", daily_dd_pct="-0.02"))
    assert blocked.allowed is False
    assert blocked.should_halt is False
    assert blocked.reason_code == ReasonCode.DAILY_LOSS_2PCT

    passed = check_portfolio_limits(_state(daily_pnl="-199", daily_dd_pct="-0.0199"))
    assert passed.allowed is True


def test_weekly_loss_exactly_5pct_blocks() -> None:
    """Weekly DD at -0.05 blocks with WEEKLY_LOSS_5PCT; -0.0499 passes."""
    blocked = check_portfolio_limits(_state(weekly_pnl="-500", weekly_dd_pct="-0.05"))
    assert blocked.allowed is False
    assert blocked.should_halt is False
    assert blocked.reason_code == ReasonCode.WEEKLY_LOSS_5PCT

    passed = check_portfolio_limits(_state(weekly_pnl="-499", weekly_dd_pct="-0.0499"))
    assert passed.allowed is True


def test_precedence_cumulative_over_weekly_over_daily() -> None:
    """Most severe breach wins: cumulative > weekly > daily."""
    all_breached = check_portfolio_limits(
        _state(
            current="8500",
            cumulative_pnl="-1500",
            cumulative_dd_pct="-0.15",
            weekly_pnl="-500",
            weekly_dd_pct="-0.05",
            daily_pnl="-200",
            daily_dd_pct="-0.02",
        )
    )
    assert all_breached.reason_code == ReasonCode.DRAWDOWN_LIMIT_15PCT

    weekly_and_daily = check_portfolio_limits(
        _state(
            cumulative_dd_pct="-0.05",
            weekly_pnl="-500",
            weekly_dd_pct="-0.05",
            daily_pnl="-200",
            daily_dd_pct="-0.02",
        )
    )
    assert weekly_and_daily.reason_code == ReasonCode.WEEKLY_LOSS_5PCT


async def test_fetch_pnl_fails_returns_none_and_fail_closed_verdict() -> None:
    """DB error on trades query returns None; caller fail_closed_verdict blocks entries."""
    mock_err = AsyncMock(side_effect=RuntimeError("db"))
    with patch("worker.risk.portfolio_risk.fetch_one", new=mock_err):
        state = await compute_portfolio_risk_state()

    assert state is None
    verdict = fail_closed_verdict("trades_pnl_unavailable")
    assert verdict.allowed is False
    assert verdict.should_halt is False
    assert verdict.reason_code == ReasonCode.RISK_LIMIT_EXCEEDED
    assert verdict.state is None


async def test_fetch_peak_fails_or_missing_returns_none() -> None:
    """Missing peak_equity row or DB read failure returns None (fail-closed)."""
    mock_missing = AsyncMock(side_effect=[_pnl_row(), None])
    with patch("worker.risk.portfolio_risk.fetch_one", new=mock_missing):
        assert await compute_portfolio_risk_state() is None

    mock_error = AsyncMock(side_effect=[_pnl_row(), OSError("timeout")])
    with patch("worker.risk.portfolio_risk.fetch_one", new=mock_error):
        assert await compute_portfolio_risk_state() is None


async def test_peak_update_failure_soft() -> None:
    """Peak equity DB write failure logs WARNING and still returns computed state."""
    mock_fetch = AsyncMock(side_effect=[_pnl_row("1500", "1500", "1500"), _peak_row("10000")])
    mock_exec = AsyncMock(side_effect=RuntimeError("write timeout"))

    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec),
        patch("worker.risk.portfolio_risk.logger.warning") as mock_warn,
    ):
        state = await compute_portfolio_risk_state()

    assert state is not None
    assert state.current_equity_inr == Decimal("11500")
    assert state.peak_equity_inr == Decimal("11500")
    mock_warn.assert_called_once()


async def test_peak_updates_only_when_current_exceeds_stored() -> None:
    """execute() UPDATE runs only when current_equity > stored_peak."""
    mock_fetch_high = AsyncMock(side_effect=[_pnl_row("1000", "1000", "1000"), _peak_row("10000")])
    mock_exec_high = AsyncMock(return_value="UPDATE 1")
    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch_high),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec_high),
    ):
        await compute_portfolio_risk_state()
    mock_exec_high.assert_awaited_once()

    mock_fetch_low = AsyncMock(side_effect=[_pnl_row("-500", "-500", "-500"), _peak_row("10000")])
    mock_exec_low = AsyncMock()
    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch_low),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec_low),
    ):
        await compute_portfolio_risk_state()
    mock_exec_low.assert_not_awaited()


async def test_peak_persisted_across_multiple_computes() -> None:
    """Drawdown on second call uses previously persisted 11000 peak without overwriting it."""
    mock_fetch_1 = AsyncMock(side_effect=[_pnl_row("1000", "1000", "1000"), _peak_row("10000")])
    mock_exec_1 = AsyncMock(return_value="UPDATE 1")
    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch_1),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec_1),
    ):
        first = await compute_portfolio_risk_state()

    assert first is not None
    assert first.peak_equity_inr == Decimal("11000")
    mock_exec_1.assert_awaited_once()

    mock_fetch_2 = AsyncMock(side_effect=[_pnl_row("0", "-1000", "-1000"), _peak_row("11000")])
    mock_exec_2 = AsyncMock()
    with (
        patch("worker.risk.portfolio_risk.fetch_one", new=mock_fetch_2),
        patch("worker.risk.portfolio_risk.execute", new=mock_exec_2),
    ):
        second = await compute_portfolio_risk_state()

    assert second is not None
    assert second.peak_equity_inr == Decimal("11000")
    assert second.current_equity_inr == Decimal("10000")
    assert second.cumulative_dd_pct == (Decimal("10000") - Decimal("11000")) / Decimal("11000")
    mock_exec_2.assert_not_awaited()
