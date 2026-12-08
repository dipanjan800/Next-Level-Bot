"""Unit tests for Task 8.3c _stage_risk and run_cycle auto-resume wiring."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import ANY, AsyncMock, patch

import pytest

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.aliases import HaltStateName
from worker.cycle import _stage_risk, run_cycle
from worker.risk.kill_switch import InvalidTransitionError
from worker.risk.models import HaltStateSnapshot, PortfolioRiskState, PositionIntent

pytestmark = pytest.mark.unit


def _parse_logs(buf: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buf.getvalue().strip().splitlines() if line.strip()]


def _intent() -> PositionIntent:
    return PositionIntent(
        symbol="ETHUSD",
        mode="swing",
        side="LONG",
        qty=1,
        entry_price_usd=Decimal("3000"),
        sl_price_usd=Decimal("2950"),
        tp_price_usd=Decimal("3100"),
        sl_distance_pct=Decimal("0.016667"),
        tp_distance_pct=Decimal("0.033333"),
        position_notional_inr=Decimal("2550"),
        risk_amount_inr=Decimal("42.5"),
        leverage=Decimal("0.255"),
        kelly_fraction_used=Decimal("0.175"),
        config_version="v1",
        ts_utc=datetime(2026, 12, 7, 14, 0, tzinfo=UTC),
    )


def _snapshot(
    *,
    state: HaltStateName = "NORMAL",
    trading_halted: bool = False,
    halt_reason: ReasonCode | None = None,
) -> HaltStateSnapshot:
    now = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)
    return HaltStateSnapshot(
        state=state,
        trading_halted=trading_halted,
        halt_reason=halt_reason,
        halt_triggered_at=now if trading_halted else None,
        halt_cleared_at=None,
        halt_cleared_by=None,
        ts_utc=now,
    )


def _risk_state(
    *,
    current: str = "10000",
    peak: str = "10000",
    cum_pnl: str = "0",
    daily_pnl: str = "0",
    weekly_pnl: str = "0",
    cum_dd: str = "0",
    daily_dd: str = "0",
    weekly_dd: str = "0",
) -> PortfolioRiskState:
    return PortfolioRiskState(
        starting_equity_inr=Decimal("10000"),
        current_equity_inr=Decimal(current),
        peak_equity_inr=Decimal(peak),
        cumulative_pnl_inr=Decimal(cum_pnl),
        daily_pnl_inr=Decimal(daily_pnl),
        weekly_pnl_inr=Decimal(weekly_pnl),
        cumulative_dd_pct=Decimal(cum_dd),
        daily_dd_pct=Decimal(daily_dd),
        weekly_dd_pct=Decimal(weekly_dd),
        computed_at=datetime(2026, 12, 7, 14, 0, tzinfo=UTC),
    )


async def test_passes_when_normal_and_no_breach() -> None:
    """NORMAL state with DD within limits forwards all PositionIntents."""
    intents = [_intent()]
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch(
            "worker.cycle.compute_portfolio_risk_state",
            AsyncMock(return_value=_risk_state()),
        ),
        patch("worker.cycle.transition_to_halted_auto", AsyncMock()) as mock_halt,
    ):
        approved = await _stage_risk("swing", intents)

    assert approved == intents
    mock_halt.assert_not_awaited()


async def test_blocks_when_halted_auto() -> None:
    """HALTED_AUTO drops all intents and skips portfolio DD computation."""
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch(
            "worker.cycle.read_current_state",
            AsyncMock(
                return_value=_snapshot(
                    state="HALTED_AUTO",
                    trading_halted=True,
                    halt_reason=ReasonCode.KILL_API_ERRORS,
                )
            ),
        ),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock()) as mock_risk,
    ):
        approved = await _stage_risk("swing", [_intent()])

    assert approved == []
    mock_risk.assert_not_awaited()


async def test_blocks_when_halted_manual() -> None:
    """HALTED_MANUAL drops all intents without computing portfolio DD."""
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch(
            "worker.cycle.read_current_state",
            AsyncMock(
                return_value=_snapshot(
                    state="HALTED_MANUAL",
                    trading_halted=True,
                    halt_reason=ReasonCode.MANUAL_HALT,
                )
            ),
        ),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock()) as mock_risk,
    ):
        approved = await _stage_risk("swing", [_intent()])

    assert approved == []
    mock_risk.assert_not_awaited()


async def test_blocks_when_recovering() -> None:
    """RECOVERING still blocks all outbound intents."""
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch(
            "worker.cycle.read_current_state",
            AsyncMock(
                return_value=_snapshot(
                    state="RECOVERING",
                    trading_halted=True,
                    halt_reason=ReasonCode.MANUAL_HALT,
                )
            ),
        ),
    ):
        approved = await _stage_risk("swing", [_intent()])

    assert approved == []


async def test_triggers_halt_on_cumulative_15pct() -> None:
    """Cumulative 15% drawdown trips HALTED_AUTO(DRAWDOWN_LIMIT_15PCT) and drops intents."""
    breached = _risk_state(current="8500", cum_pnl="-1500", cum_dd="-0.15")
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock(return_value=breached)),
        patch("worker.cycle.transition_to_halted_auto", AsyncMock(return_value=True)) as mock_halt,
    ):
        approved = await _stage_risk("swing", [_intent()])

    assert approved == []
    mock_halt.assert_awaited_once_with(ReasonCode.DRAWDOWN_LIMIT_15PCT)


async def test_triggers_halt_on_daily_2pct() -> None:
    """Daily 2% loss trips HALTED_AUTO(DAILY_LOSS_2PCT) and drops intents."""
    breached = _risk_state(current="9800", cum_pnl="-200", daily_pnl="-200", daily_dd="-0.02")
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock(return_value=breached)),
        patch("worker.cycle.transition_to_halted_auto", AsyncMock(return_value=True)) as mock_halt,
    ):
        approved = await _stage_risk("swing", [_intent()])

    assert approved == []
    mock_halt.assert_awaited_once_with(ReasonCode.DAILY_LOSS_2PCT)


async def test_triggers_halt_on_weekly_5pct() -> None:
    """Weekly 5% loss trips HALTED_AUTO(WEEKLY_LOSS_5PCT) and drops intents."""
    breached = _risk_state(current="9500", cum_pnl="-500", weekly_pnl="-500", weekly_dd="-0.05")
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock(return_value=breached)),
        patch("worker.cycle.transition_to_halted_auto", AsyncMock(return_value=True)) as mock_halt,
    ):
        approved = await _stage_risk("swing", [_intent()])

    assert approved == []
    mock_halt.assert_awaited_once_with(ReasonCode.WEEKLY_LOSS_5PCT)


async def test_auto_resumes_daily_then_proceeds() -> None:
    """auto_resume_check resets DAILY_LOSS_2PCT to NORMAL so intents proceed through run_cycle."""
    intents = [_intent()]
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=True)) as mock_resume,
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch(
            "worker.cycle.compute_portfolio_risk_state",
            AsyncMock(return_value=_risk_state()),
        ),
    ):
        approved = await _stage_risk("swing", intents)
    assert approved == intents
    mock_resume.assert_awaited_once()

    # Also verify run_cycle invokes auto_resume_check BEFORE halt_check so resumed cycles proceed
    call_order: list[str] = []

    async def _fake_resume() -> bool:
        call_order.append("auto_resume")
        return True

    async def _fake_halt_fetch(*_args: object) -> dict[str, object]:
        call_order.append("halt_fetch")
        return {"trading_halted": False, "halt_reason": None}

    with (
        patch("worker.cycle.auto_resume_check", side_effect=_fake_resume),
        patch("worker.cycle.fetch_one", side_effect=_fake_halt_fetch),
        patch("worker.cycle._stage_data", AsyncMock()),
        patch("worker.cycle._stage_gate", AsyncMock(return_value=["ETHUSD"])),
        patch("worker.cycle._stage_regime", AsyncMock(return_value=[])),
        patch("worker.cycle._stage_mtf", AsyncMock(return_value=[])),
        patch("worker.cycle._stage_structure", AsyncMock(return_value=[])),
        patch("worker.cycle._stage_strategy", AsyncMock(return_value=[])),
        patch("worker.cycle._stage_eligibility", AsyncMock(return_value=[])),
        patch("worker.cycle._stage_sizing", AsyncMock(return_value=intents)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock(return_value=_risk_state())),
        patch("worker.cycle._stage_advisory", AsyncMock()) as mock_adv,
        patch("worker.cycle._stage_execution", AsyncMock()) as mock_exec,
    ):
        await run_cycle("swing")

    assert call_order == ["auto_resume", "halt_fetch", "auto_resume"]
    mock_adv.assert_awaited_once_with(
        "swing",
        intents,
        aligned_classifications=[],
        structures=[],
        eligible_signals=[],
    )
    mock_exec.assert_awaited_once_with(
        "swing",
        intents,
        cycle_ts=ANY,
        advisories=mock_adv.return_value,
    )


async def test_fails_closed_on_portfolio_risk_none() -> None:
    """When compute_portfolio_risk_state returns None, _stage_risk fails closed returning []."""
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock(return_value=None)),
        patch("worker.cycle.transition_to_halted_auto", AsyncMock()) as mock_halt,
    ):
        approved = await _stage_risk("swing", [_intent()])

    assert approved == []
    mock_halt.assert_not_awaited()


async def test_transition_db_error_logs_but_drops_intents() -> None:
    """DB error inside transition_to_halted_auto logs ERROR and still drops intents."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    breached = _risk_state(current="8500", cum_pnl="-1500", cum_dd="-0.15")

    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock(return_value=breached)),
        patch(
            "worker.cycle.transition_to_halted_auto",
            AsyncMock(side_effect=RuntimeError("db_write_err")),
        ),
    ):
        approved = await _stage_risk("swing", [_intent()])

    assert approved == []
    events = [entry["event"] for entry in _parse_logs(buf)]
    assert "halt_transition_failed" in events


async def test_empty_intents_still_checks_halt_and_logs_cycle_stage() -> None:
    """Empty intents still runs halt check and emits risk_skipped_no_intents + cycle_stage."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)

    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())) as mock_read,
    ):
        approved = await _stage_risk("swing", [])

    assert approved == []
    mock_read.assert_awaited_once()
    logs = _parse_logs(buf)
    events = [entry["event"] for entry in logs]
    assert "risk_skipped_no_intents" in events
    risk_stages = [
        entry for entry in logs if entry["event"] == "cycle_stage" and entry.get("stage") == "risk"
    ]
    assert len(risk_stages) == 1
    assert risk_stages[0]["intents_count"] == 0


async def test_empty_intents_skips_dd_check() -> None:
    """Empty intents avoids unnecessary compute_portfolio_risk_state DB queries."""
    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock()) as mock_risk,
    ):
        approved = await _stage_risk("swing", [])

    assert approved == []
    mock_risk.assert_not_awaited()


async def test_auto_resume_crash_does_not_kill_cycle() -> None:
    """Unexpected exception in auto_resume_check logs auto_resume_crashed and proceeds."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    intents = [_intent()]

    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(side_effect=RuntimeError("boom"))),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch(
            "worker.cycle.compute_portfolio_risk_state",
            AsyncMock(return_value=_risk_state()),
        ),
    ):
        approved = await _stage_risk("swing", intents)

    assert approved == intents
    events = [entry["event"] for entry in _parse_logs(buf)]
    assert "auto_resume_crashed" in events


async def test_concurrent_halt_lost_still_drops_intents() -> None:
    """InvalidTransitionError race during DD halt logs concurrent_dd_halt_lost & drops intents."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    breached = _risk_state(current="9500", cum_pnl="-500", weekly_pnl="-500", weekly_dd="-0.05")

    with (
        patch("worker.cycle.auto_resume_check", AsyncMock(return_value=False)),
        patch("worker.cycle.read_current_state", AsyncMock(return_value=_snapshot())),
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock(return_value=breached)),
        patch(
            "worker.cycle.transition_to_halted_auto",
            AsyncMock(side_effect=InvalidTransitionError("already halted")),
        ),
    ):
        approved = await _stage_risk("swing", [_intent()])

    assert approved == []
    events = [entry["event"] for entry in _parse_logs(buf)]
    assert "concurrent_dd_halt_lost" in events
