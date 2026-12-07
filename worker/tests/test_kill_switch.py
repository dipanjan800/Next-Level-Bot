"""Unit tests for Task 8.3b persistent kill-switch state machine."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from shared.constants.reason_codes import ReasonCode
from worker.risk.kill_switch import (
    AUTO_RESUME_CLEARED_BY,
    InvalidTransitionError,
    KillSwitchState,
    auto_resume_check,
    can_auto_resume,
    log_reconciliation_failed,
    read_current_state,
    transition_to_halted_auto,
    transition_to_halted_manual,
    transition_to_normal,
    transition_to_recovering,
)
from worker.risk.models import PortfolioLimitVerdict, PortfolioRiskState

pytestmark = pytest.mark.unit


def _state_row(
    *,
    state: str = "NORMAL",
    trading_halted: bool = False,
    halt_reason: str | None = None,
    halt_triggered_at: datetime | None = None,
    halt_cleared_at: datetime | None = None,
    halt_cleared_by: str | None = None,
    ts_utc: datetime | None = None,
) -> dict[str, Any]:
    return {
        "state": state,
        "trading_halted": trading_halted,
        "halt_reason": halt_reason,
        "halt_triggered_at": halt_triggered_at,
        "halt_cleared_at": halt_cleared_at,
        "halt_cleared_by": halt_cleared_by,
        "ts_utc": ts_utc or datetime(2026, 12, 7, 12, 0, tzinfo=UTC),
    }


def _healthy_risk_state() -> PortfolioRiskState:
    return PortfolioRiskState(
        starting_equity_inr=Decimal("10000"),
        current_equity_inr=Decimal("10000"),
        peak_equity_inr=Decimal("10000"),
        cumulative_pnl_inr=Decimal("0"),
        daily_pnl_inr=Decimal("0"),
        weekly_pnl_inr=Decimal("0"),
        cumulative_dd_pct=Decimal("0"),
        daily_dd_pct=Decimal("0"),
        weekly_dd_pct=Decimal("0"),
        computed_at=datetime(2026, 12, 7, 19, 0, tzinfo=UTC),
    )


def _breached_risk_state() -> PortfolioRiskState:
    return PortfolioRiskState(
        starting_equity_inr=Decimal("10000"),
        current_equity_inr=Decimal("8500"),
        peak_equity_inr=Decimal("10000"),
        cumulative_pnl_inr=Decimal("-1500"),
        daily_pnl_inr=Decimal("0"),
        weekly_pnl_inr=Decimal("0"),
        cumulative_dd_pct=Decimal("-0.15"),
        daily_dd_pct=Decimal("0"),
        weekly_dd_pct=Decimal("0"),
        computed_at=datetime(2026, 12, 7, 19, 0, tzinfo=UTC),
    )


async def test_normal_to_halted_auto() -> None:
    """NORMAL -> HALTED_AUTO updates atomically with halt_reason and NULL clear fields."""
    mock_fetch = AsyncMock(return_value=_state_row(state="NORMAL", trading_halted=False))
    mock_exec = AsyncMock(return_value="UPDATE 1")

    with (
        patch("worker.risk.kill_switch.fetch_one", new=mock_fetch),
        patch("worker.risk.kill_switch.execute", new=mock_exec),
    ):
        changed = await transition_to_halted_auto(ReasonCode.KILL_API_ERRORS)

    assert changed is True
    sql, *params = mock_exec.call_args.args
    assert "halt_cleared_at = NULL" in sql
    assert "halt_cleared_by = NULL" in sql
    assert params == ["HALTED_AUTO", "KILL_API_ERRORS", 1, "NORMAL"]


async def test_normal_to_halted_manual() -> None:
    """NORMAL -> HALTED_MANUAL writes MANUAL_HALT reason and keeps clear fields NULL."""
    mock_fetch = AsyncMock(return_value=_state_row(state="NORMAL", trading_halted=False))
    mock_exec = AsyncMock(return_value="UPDATE 1")

    with (
        patch("worker.risk.kill_switch.fetch_one", new=mock_fetch),
        patch("worker.risk.kill_switch.execute", new=mock_exec),
    ):
        changed = await transition_to_halted_manual("operator@dashboard")

    assert changed is True
    assert mock_exec.call_args.args[1:] == ("HALTED_MANUAL", "MANUAL_HALT", 1, "NORMAL")


async def test_halted_auto_to_recovering() -> None:
    """HALTED_AUTO -> RECOVERING keeps halt metadata and leaves halt_cleared_* NULL."""
    trigger = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    row = _state_row(
        state="HALTED_AUTO",
        trading_halted=True,
        halt_reason="KILL_API_ERRORS",
        halt_triggered_at=trigger,
    )
    mock_fetch = AsyncMock(return_value=row)
    mock_exec = AsyncMock(return_value="UPDATE 1")

    with (
        patch("worker.risk.kill_switch.fetch_one", new=mock_fetch),
        patch("worker.risk.kill_switch.execute", new=mock_exec),
    ):
        changed = await transition_to_recovering("operator@dashboard")

    assert changed is True
    sql, *params = mock_exec.call_args.args
    assert "halt_cleared_at = NULL" in sql
    assert "halt_cleared_by = NULL" in sql
    assert "halt_reason" not in sql
    assert params == ["RECOVERING", 1, "HALTED_AUTO"]


async def test_halted_manual_to_recovering() -> None:
    """HALTED_MANUAL -> RECOVERING transitions cleanly with WHERE state = HALTED_MANUAL."""
    trigger = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    row = _state_row(
        state="HALTED_MANUAL",
        trading_halted=True,
        halt_reason="MANUAL_HALT",
        halt_triggered_at=trigger,
    )
    mock_fetch = AsyncMock(return_value=row)
    mock_exec = AsyncMock(return_value="UPDATE 1")

    with (
        patch("worker.risk.kill_switch.fetch_one", new=mock_fetch),
        patch("worker.risk.kill_switch.execute", new=mock_exec),
    ):
        changed = await transition_to_recovering("operator@dashboard")

    assert changed is True
    assert mock_exec.call_args.args[1:] == ("RECOVERING", 1, "HALTED_MANUAL")


async def test_recovering_to_normal() -> None:
    """RECOVERING -> NORMAL sets cleared_at/cleared_by, clears reason, keeps trigger."""
    trigger = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    row = _state_row(
        state="RECOVERING",
        trading_halted=True,
        halt_reason="KILL_API_ERRORS",
        halt_triggered_at=trigger,
    )
    mock_fetch = AsyncMock(return_value=row)
    mock_exec = AsyncMock(return_value="UPDATE 1")

    with (
        patch("worker.risk.kill_switch.fetch_one", new=mock_fetch),
        patch("worker.risk.kill_switch.execute", new=mock_exec),
    ):
        changed = await transition_to_normal("worker_reconciliation")

    assert changed is True
    sql, *params = mock_exec.call_args.args
    assert "trading_halted = false" in sql
    assert "halt_reason = NULL" in sql
    assert "halt_cleared_at = NOW()" in sql
    assert "halt_cleared_by = $2" in sql
    assert "halt_triggered_at" not in sql
    assert params == ["NORMAL", "worker_reconciliation", 1, "RECOVERING"]


async def test_auto_resume_daily_reset() -> None:
    """DAILY_LOSS_2PCT auto-resumes directly HALTED_AUTO -> NORMAL after midnight + 1h."""
    trigger = datetime(2026, 12, 7, 16, 0, tzinfo=UTC)  # 21:30 IST on Dec 7
    now = datetime(2026, 12, 7, 19, 0, tzinfo=UTC)  # 00:30 IST on Dec 8 (>1h & rolled over)
    row = _state_row(
        state="HALTED_AUTO",
        trading_halted=True,
        halt_reason="DAILY_LOSS_2PCT",
        halt_triggered_at=trigger,
    )
    mock_fetch = AsyncMock(side_effect=[row, row])
    mock_exec = AsyncMock(return_value="UPDATE 1")
    healthy = _healthy_risk_state()
    pass_verdict = PortfolioLimitVerdict(
        allowed=True, should_halt=False, reason_code=None, detail="within_limits", state=healthy
    )

    with (
        patch("worker.risk.kill_switch.fetch_one", new=mock_fetch),
        patch("worker.risk.kill_switch.execute", new=mock_exec),
        patch(
            "worker.risk.kill_switch.compute_portfolio_risk_state", AsyncMock(return_value=healthy)
        ),
        patch("worker.risk.kill_switch.check_portfolio_limits", return_value=pass_verdict),
    ):
        resumed = await auto_resume_check(now_utc=now)

    assert resumed is True
    assert mock_exec.call_args.args[1:] == ("NORMAL", AUTO_RESUME_CLEARED_BY, 1, "HALTED_AUTO")


async def test_auto_resume_weekly_reset() -> None:
    """WEEKLY_LOSS_5PCT auto-resumes directly HALTED_AUTO -> NORMAL after Monday 00:00 IST."""
    trigger = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)  # Sunday 17:30 IST
    now = datetime(2026, 12, 13, 19, 0, tzinfo=UTC)  # Monday 00:30 IST (>1h & new IST week)
    row = _state_row(
        state="HALTED_AUTO",
        trading_halted=True,
        halt_reason="WEEKLY_LOSS_5PCT",
        halt_triggered_at=trigger,
    )
    mock_fetch = AsyncMock(side_effect=[row, row])
    mock_exec = AsyncMock(return_value="UPDATE 1")
    healthy = _healthy_risk_state()

    with (
        patch("worker.risk.kill_switch.fetch_one", new=mock_fetch),
        patch("worker.risk.kill_switch.execute", new=mock_exec),
        patch(
            "worker.risk.kill_switch.compute_portfolio_risk_state", AsyncMock(return_value=healthy)
        ),
    ):
        resumed = await auto_resume_check(now_utc=now)

    assert resumed is True
    assert mock_exec.call_args.args[1:] == ("NORMAL", AUTO_RESUME_CLEARED_BY, 1, "HALTED_AUTO")


async def test_cannot_transition_from_halted_to_halted() -> None:
    """Cross-halt transitions HALTED_AUTO <-> HALTED_MANUAL raise InvalidTransitionError."""
    auto_row = _state_row(
        state="HALTED_AUTO",
        trading_halted=True,
        halt_reason="KILL_API_ERRORS",
        halt_triggered_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )
    manual_row = _state_row(
        state="HALTED_MANUAL",
        trading_halted=True,
        halt_reason="MANUAL_HALT",
        halt_triggered_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )

    with (
        patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=auto_row)),
        patch("worker.risk.kill_switch.execute", AsyncMock()) as mock_exec,
        pytest.raises(InvalidTransitionError),
    ):
        await transition_to_halted_manual("op")
    mock_exec.assert_not_awaited()

    with (
        patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=manual_row)),
        patch("worker.risk.kill_switch.execute", AsyncMock()) as mock_exec_2,
        pytest.raises(InvalidTransitionError),
    ):
        await transition_to_halted_auto(ReasonCode.KILL_WS_DISCONNECT)
    mock_exec_2.assert_not_awaited()


async def test_cannot_transition_recovering_to_halted() -> None:
    """FORBID RECOVERING -> HALTED_* (must stay in RECOVERING on dirty reconciliation)."""
    rec_row = _state_row(
        state="RECOVERING",
        trading_halted=True,
        halt_reason="KILL_API_ERRORS",
        halt_triggered_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )

    with (
        patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=rec_row)),
        patch("worker.risk.kill_switch.execute", AsyncMock()) as mock_exec,
    ):
        with pytest.raises(InvalidTransitionError):
            await transition_to_halted_auto(ReasonCode.POSITION_MISMATCH)
        with pytest.raises(InvalidTransitionError):
            await transition_to_halted_manual("op")
    mock_exec.assert_not_awaited()


async def test_cannot_transition_normal_to_normal() -> None:
    """No-op NORMAL -> NORMAL or HALTED_MANUAL -> NORMAL raise InvalidTransitionError."""
    normal_row = _state_row(state="NORMAL", trading_halted=False)
    manual_row = _state_row(
        state="HALTED_MANUAL",
        trading_halted=True,
        halt_reason="MANUAL_HALT",
        halt_triggered_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )

    with (
        patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=normal_row)),
        pytest.raises(InvalidTransitionError),
    ):
        await transition_to_normal("op")

    with (
        patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=manual_row)),
        pytest.raises(InvalidTransitionError),
    ):
        await transition_to_normal("op")


async def test_dd_halt_does_not_auto_resume() -> None:
    """Cumulative 15% drawdown halt NEVER auto-resumes even after IST rollover."""
    row = _state_row(
        state="HALTED_AUTO",
        trading_halted=True,
        halt_reason="DRAWDOWN_LIMIT_15PCT",
        halt_triggered_at=datetime(2026, 12, 6, 10, 0, tzinfo=UTC),
    )

    with (
        patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=row)),
        patch("worker.risk.kill_switch.execute", AsyncMock()) as mock_exec,
    ):
        resumed = await auto_resume_check(now_utc=datetime(2026, 12, 8, 10, 0, tzinfo=UTC))

    assert resumed is False
    mock_exec.assert_not_awaited()


async def test_system_failure_halt_does_not_auto_resume() -> None:
    """System failure halts require manual resume and never auto-resume."""
    for reason in (
        ReasonCode.KILL_API_ERRORS,
        ReasonCode.KILL_WS_DISCONNECT,
        ReasonCode.KILL_LLM_TIMEOUT,
        ReasonCode.REDIS_UNAVAILABLE,
        ReasonCode.POSITION_MISMATCH,
    ):
        row = _state_row(
            state="HALTED_AUTO",
            trading_halted=True,
            halt_reason=reason.value,
            halt_triggered_at=datetime(2026, 12, 6, 10, 0, tzinfo=UTC),
        )
        with (
            patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=row)),
            patch("worker.risk.kill_switch.execute", AsyncMock()) as mock_exec,
        ):
            resumed = await auto_resume_check(now_utc=datetime(2026, 12, 8, 10, 0, tzinfo=UTC))
        assert resumed is False
        mock_exec.assert_not_awaited()


async def test_read_state_db_error_returns_halted() -> None:
    """DB error or missing row fails closed to synthetic HALTED_AUTO with TRADING_HALTED."""
    now = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)

    with (
        patch(
            "worker.risk.kill_switch.fetch_one", AsyncMock(side_effect=RuntimeError("conn lost"))
        ),
        patch("worker.risk.kill_switch.logger.error") as mock_err,
    ):
        snap = await read_current_state(now_utc=now)

    assert snap.state == KillSwitchState.HALTED_AUTO
    assert snap.trading_halted is True
    assert snap.halt_reason == ReasonCode.TRADING_HALTED
    assert snap.halt_triggered_at is None
    assert snap.halt_cleared_at is None
    assert snap.halt_cleared_by is None
    assert snap.ts_utc == now
    mock_err.assert_called_once()
    assert mock_err.call_args.args[0] == "state_read_failed_fail_closed"

    with patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=None)):
        missing_snap = await read_current_state(now_utc=now)
    assert missing_snap.trading_halted is True
    assert missing_snap.halt_reason == ReasonCode.TRADING_HALTED


def test_auto_resume_cooldown_prevents_midnight_flapping() -> None:
    """Rollover at 00:30 IST fails cooldown if halt triggered < 1 hour earlier (23:45 IST)."""
    # 2026-12-07 23:45 IST = 2026-12-07 18:15 UTC; 00:30 IST = 2026-12-07 19:00 UTC (45m later)
    trigger = datetime(2026, 12, 7, 18, 15, tzinfo=UTC)
    too_soon = datetime(2026, 12, 7, 19, 0, tzinfo=UTC)
    exact_one_hour = datetime(2026, 12, 7, 19, 15, tzinfo=UTC)

    assert can_auto_resume(trigger, too_soon, ReasonCode.DAILY_LOSS_2PCT) is False
    assert can_auto_resume(trigger, exact_one_hour, ReasonCode.DAILY_LOSS_2PCT) is True

    # Same IST day (e.g. 08:00 IST -> 12:00 IST, 4h passed but same day) -> still False
    same_day_trigger = datetime(2026, 12, 7, 2, 30, tzinfo=UTC)
    same_day_later = datetime(2026, 12, 7, 6, 30, tzinfo=UTC)
    assert can_auto_resume(same_day_trigger, same_day_later, ReasonCode.DAILY_LOSS_2PCT) is False


async def test_auto_resume_fails_if_risk_still_breached() -> None:
    """Even after IST rollover + 1h, breached DD keeps state halted."""
    row = _state_row(
        state="HALTED_AUTO",
        trading_halted=True,
        halt_reason="DAILY_LOSS_2PCT",
        halt_triggered_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )
    breached = _breached_risk_state()

    with (
        patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=row)),
        patch(
            "worker.risk.kill_switch.compute_portfolio_risk_state", AsyncMock(return_value=breached)
        ),
        patch("worker.risk.kill_switch.execute", AsyncMock()) as mock_exec,
    ):
        resumed = await auto_resume_check(now_utc=datetime(2026, 12, 7, 20, 0, tzinfo=UTC))

    assert resumed is False
    mock_exec.assert_not_awaited()


async def test_auto_resume_stays_halted_if_db_fails() -> None:
    """When portfolio risk DB read returns None, auto_resume_check fails closed."""
    row = _state_row(
        state="HALTED_AUTO",
        trading_halted=True,
        halt_reason="DAILY_LOSS_2PCT",
        halt_triggered_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
    )

    with (
        patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=row)),
        patch("worker.risk.kill_switch.compute_portfolio_risk_state", AsyncMock(return_value=None)),
        patch("worker.risk.kill_switch.execute", AsyncMock()) as mock_exec,
    ):
        resumed = await auto_resume_check(now_utc=datetime(2026, 12, 7, 20, 0, tzinfo=UTC))

    assert resumed is False
    mock_exec.assert_not_awaited()


async def test_concurrent_transition_lost_returns_cleanly() -> None:
    """UPDATE 0 from concurrent state transition logs WARNING and returns False."""
    normal_row = _state_row(state="NORMAL", trading_halted=False)

    with (
        patch("worker.risk.kill_switch.fetch_one", AsyncMock(return_value=normal_row)),
        patch("worker.risk.kill_switch.execute", AsyncMock(return_value="UPDATE 0")),
        patch("worker.risk.kill_switch.logger.warning") as mock_warn,
    ):
        changed = await transition_to_halted_auto(ReasonCode.KILL_API_ERRORS)

    assert changed is False
    mock_warn.assert_called_once()
    assert mock_warn.call_args.args[0] == "concurrent_transition_lost"


def test_log_reconciliation_failed_keeps_recovering_log_event() -> None:
    """Dirty reconciliation logs reconciliation_failed_staying_recovering without raising."""
    with patch("worker.risk.kill_switch.logger.error") as mock_err:
        log_reconciliation_failed("position_qty_mismatch")

    mock_err.assert_called_once()
    assert mock_err.call_args.args[0] == "reconciliation_failed_staying_recovering"
