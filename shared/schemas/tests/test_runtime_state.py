"""Offline unit tests for Position, Advisory, HaltState, and StrategySignal schemas."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from shared.constants import ReasonCode
from shared.schemas import Advisory, HaltState, Position, StrategySignal

UTC_NOW = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)


def test_position_long_valid() -> None:
    """Position accepts LONG with sl_price < entry_price < tp_price."""
    pos = Position(
        symbol="ETHUSD",
        mode="intraday",
        side="LONG",
        qty=Decimal("0.02000000"),
        entry_price=Decimal("2500.000000"),
        sl_price=Decimal("2450.000000"),
        tp_price=Decimal("2600.000000"),
        liquidation_dist_pct=18.5,
        unrealized_pnl_inr=Decimal("125.50"),
        config_version="v1",
        ts_utc=UTC_NOW,
    )
    assert pos.side == "LONG"
    assert pos.sl_price < pos.entry_price < pos.tp_price


def test_position_short_valid() -> None:
    """Position accepts SHORT with tp_price < entry_price < sl_price."""
    pos = Position(
        symbol="PAXGUSD",
        mode="swing",
        side="SHORT",
        qty=Decimal("0.01000000"),
        entry_price=Decimal("2650.000000"),
        sl_price=Decimal("2700.000000"),
        tp_price=Decimal("2550.000000"),
        liquidation_dist_pct=22.0,
        unrealized_pnl_inr=Decimal("0.00"),
        config_version="v1",
        ts_utc=UTC_NOW,
    )
    assert pos.side == "SHORT"
    assert pos.tp_price < pos.entry_price < pos.sl_price


def test_position_rejects_none_side() -> None:
    """Position rejects side='NONE'."""
    with pytest.raises(ValidationError, match="LONG or SHORT"):
        Position(
            symbol="ETHUSD",
            mode="scalping",
            side="NONE",
            qty=Decimal("0.01"),
            entry_price=Decimal("2500"),
            sl_price=Decimal("2450"),
            tp_price=Decimal("2600"),
            liquidation_dist_pct=15.0,
            unrealized_pnl_inr=Decimal("0"),
            config_version="v1",
            ts_utc=UTC_NOW,
        )


def test_position_rejects_long_sl_ge_entry() -> None:
    """Position rejects LONG when sl_price >= entry_price."""
    with pytest.raises(ValidationError, match="sl_price < entry_price < tp_price"):
        Position(
            symbol="ETHUSD",
            mode="intraday",
            side="LONG",
            qty=Decimal("0.01"),
            entry_price=Decimal("2500"),
            sl_price=Decimal("2500"),
            tp_price=Decimal("2600"),
            liquidation_dist_pct=15.0,
            unrealized_pnl_inr=Decimal("0"),
            config_version="v1",
            ts_utc=UTC_NOW,
        )


def test_position_rejects_short_tp_ge_entry() -> None:
    """Position rejects SHORT when tp_price >= entry_price."""
    with pytest.raises(ValidationError, match="tp_price < entry_price < sl_price"):
        Position(
            symbol="ETHUSD",
            mode="intraday",
            side="SHORT",
            qty=Decimal("0.01"),
            entry_price=Decimal("2500"),
            sl_price=Decimal("2600"),
            tp_price=Decimal("2500"),
            liquidation_dist_pct=15.0,
            unrealized_pnl_inr=Decimal("0"),
            config_version="v1",
            ts_utc=UTC_NOW,
        )


def test_position_accepts_negative_pnl() -> None:
    """Position permits negative unrealized_pnl_inr values."""
    pos = Position(
        symbol="ETHUSD",
        mode="intraday",
        side="LONG",
        qty=Decimal("0.01"),
        entry_price=Decimal("2500"),
        sl_price=Decimal("2450"),
        tp_price=Decimal("2600"),
        liquidation_dist_pct=12.0,
        unrealized_pnl_inr=Decimal("-180.75"),
        config_version="v1",
        ts_utc=UTC_NOW,
    )
    assert pos.unrealized_pnl_inr == Decimal("-180.75")


def test_position_rejects_extra_field() -> None:
    """Position forbids unknown fields."""
    with pytest.raises(ValidationError):
        Position.model_validate(
            {
                "symbol": "ETHUSD",
                "mode": "intraday",
                "side": "LONG",
                "qty": "0.01",
                "entry_price": "2500",
                "sl_price": "2450",
                "tp_price": "2600",
                "liquidation_dist_pct": 12.0,
                "unrealized_pnl_inr": "10.00",
                "config_version": "v1",
                "ts_utc": UTC_NOW,
                "extra_field": "bad",
            }
        )


def test_position_rejects_naive_datetime() -> None:
    """Position rejects naive ts_utc datetimes."""
    with pytest.raises(ValidationError, match="UTC"):
        Position(
            symbol="ETHUSD",
            mode="intraday",
            side="LONG",
            qty=Decimal("0.01"),
            entry_price=Decimal("2500"),
            sl_price=Decimal("2450"),
            tp_price=Decimal("2600"),
            liquidation_dist_pct=12.0,
            unrealized_pnl_inr=Decimal("0"),
            config_version="v1",
            ts_utc=datetime(2026, 12, 3, 4, 0),
        )


def test_advisory_trade_valid() -> None:
    """Advisory validates a normal TRADE decision from OpenRouter."""
    adv = Advisory(
        symbol="ETHUSD",
        mode="intraday",
        decision="TRADE",
        bull_view="Sweep of range low reclaimed with strong volume.",
        bear_view="Overhead 1h supply sits near 2620.",
        risk_note="SL anchored below sweep wick.",
        summary="Long setup aligned with trending 1h structure.",
        provider="openrouter",
        prompt_version="p1",
        fallback_used=False,
        config_version="v1",
        ts_utc=UTC_NOW,
    )
    assert adv.decision == "TRADE"
    assert adv.fallback_used is False


def test_advisory_fallback_requires_template_provider() -> None:
    """Advisory rejects fallback_used=True unless provider is deterministic_template."""
    with pytest.raises(ValidationError, match="deterministic_template"):
        Advisory(
            symbol="ETHUSD",
            mode="intraday",
            decision="NO_TRADE",
            summary="Advisory unavailable -- using deterministic fallback.",
            provider="openrouter",
            prompt_version="p1",
            fallback_used=True,
            config_version="v1",
            ts_utc=UTC_NOW,
        )


def test_advisory_veto_requires_risk_note() -> None:
    """Advisory requires risk_note when decision is VETO."""
    with pytest.raises(ValidationError, match="risk_note required"):
        Advisory(
            symbol="PAXGUSD",
            mode="swing",
            decision="VETO",
            risk_note=None,
            summary="Setup rejected by risk review node.",
            provider="ollama",
            prompt_version="p2",
            fallback_used=False,
            config_version="v1",
            ts_utc=UTC_NOW,
        )


def test_haltstate_normal_not_halted() -> None:
    """HaltState validates NORMAL with trading_halted=False and halt_reason=None."""
    state = HaltState(
        state="NORMAL",
        trading_halted=False,
        halt_reason=None,
        halt_triggered_at=None,
        halt_cleared_at=UTC_NOW,
        halt_cleared_by="operator",
        ts_utc=UTC_NOW,
    )
    assert state.state == "NORMAL"
    assert state.trading_halted is False


def test_haltstate_halted_auto_requires_reason_and_trigger() -> None:
    """HaltState rejects HALTED_AUTO missing halt_reason or halt_triggered_at."""
    with pytest.raises(ValidationError, match="halt_reason required"):
        HaltState(
            state="HALTED_AUTO",
            trading_halted=True,
            halt_reason=None,
            halt_triggered_at=UTC_NOW,
            ts_utc=UTC_NOW,
        )
    with pytest.raises(ValidationError, match="halt_triggered_at required"):
        HaltState(
            state="HALTED_AUTO",
            trading_halted=True,
            halt_reason=ReasonCode.KILL_API_ERRORS,
            halt_triggered_at=None,
            ts_utc=UTC_NOW,
        )


def test_haltstate_recovering_still_halted() -> None:
    """HaltState enforces trading_halted=True during RECOVERING."""
    recovering = HaltState(
        state="RECOVERING",
        trading_halted=True,
        halt_reason=ReasonCode.KILL_WS_DISCONNECT,
        halt_triggered_at=UTC_NOW,
        ts_utc=UTC_NOW,
    )
    assert recovering.trading_halted is True

    with pytest.raises(ValidationError, match="RECOVERING"):
        HaltState(
            state="RECOVERING",
            trading_halted=False,
            halt_reason=ReasonCode.KILL_WS_DISCONNECT,
            halt_triggered_at=UTC_NOW,
            ts_utc=UTC_NOW,
        )


def test_strategysignal_none_requires_reason() -> None:
    """StrategySignal rejects signal='NONE' without reason_code."""
    with pytest.raises(ValidationError, match="reason_code required"):
        StrategySignal(
            signal="NONE",
            confidence=0.0,
            reason_code=None,
            strategy_mode="breakout_v2",
            config_version="v1",
            ts_utc=UTC_NOW,
        )


def test_strategysignal_long_valid() -> None:
    """StrategySignal accepts LONG with free-form strategy_mode."""
    sig = StrategySignal(
        signal="LONG",
        confidence=0.82,
        reason_code=None,
        strategy_mode="breakout_v2",
        config_version="v1",
        ts_utc=UTC_NOW,
    )
    assert sig.signal == "LONG"
    assert sig.strategy_mode == "breakout_v2"
