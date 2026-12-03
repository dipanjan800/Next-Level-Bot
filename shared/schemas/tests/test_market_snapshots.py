"""Offline unit tests for GateSnapshot, Regime, and StructureState schemas."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from shared.constants import ReasonCode
from shared.schemas import GateSnapshot, Regime, StructureState

UTC_NOW = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)
IST = timezone(timedelta(hours=5, minutes=30))


def test_gate_valid_pass() -> None:
    """GateSnapshot accepts a passing evaluation without a reason_code."""
    snap = GateSnapshot(
        symbol="ETHUSD",
        mode="intraday",
        adx=28.5,
        choppiness=38.2,
        atr=42.1,
        rvol=1.45,
        bb_width=0.032,
        passed=True,
        reason_code=None,
        config_version="v1",
        ts_utc=UTC_NOW,
    )
    assert snap.passed is True
    assert snap.reason_code is None


def test_gate_valid_blocked() -> None:
    """GateSnapshot accepts a blocked evaluation with GATE_BLOCKED."""
    snap = GateSnapshot(
        symbol="ETHUSD",
        mode="scalping",
        adx=14.0,
        choppiness=64.0,
        atr=18.0,
        rvol=0.6,
        bb_width=0.011,
        passed=False,
        reason_code=ReasonCode.GATE_BLOCKED,
        config_version="v2",
        ts_utc=UTC_NOW,
    )
    assert snap.passed is False
    assert snap.reason_code == ReasonCode.GATE_BLOCKED


def test_gate_rejects_fail_without_reason() -> None:
    """GateSnapshot rejects passed=False when reason_code is None."""
    with pytest.raises(ValidationError, match="reason_code required"):
        GateSnapshot(
            symbol="ETHUSD",
            mode="intraday",
            adx=15.0,
            choppiness=60.0,
            atr=20.0,
            rvol=0.8,
            bb_width=0.02,
            passed=False,
            reason_code=None,
            config_version="v1",
            ts_utc=UTC_NOW,
        )


def test_gate_rejects_extra_field() -> None:
    """GateSnapshot forbids unknown fields via ConfigDict(extra='forbid')."""
    with pytest.raises(ValidationError):
        GateSnapshot.model_validate(
            {
                "symbol": "ETHUSD",
                "mode": "swing",
                "adx": 30.0,
                "choppiness": 40.0,
                "atr": 50.0,
                "rvol": 1.2,
                "bb_width": 0.04,
                "passed": True,
                "reason_code": None,
                "config_version": "v1",
                "ts_utc": UTC_NOW,
                "unexpected": 123,
            }
        )


def test_gate_rejects_naive_datetime() -> None:
    """GateSnapshot rejects naive and non-UTC datetimes."""
    with pytest.raises(ValidationError, match="UTC"):
        GateSnapshot(
            symbol="ETHUSD",
            mode="intraday",
            adx=27.0,
            choppiness=42.0,
            atr=35.0,
            rvol=1.1,
            bb_width=0.03,
            passed=True,
            reason_code=None,
            config_version="v1",
            ts_utc=datetime(2026, 12, 3, 4, 0),
        )
    with pytest.raises(ValidationError, match="UTC"):
        GateSnapshot(
            symbol="ETHUSD",
            mode="intraday",
            adx=27.0,
            choppiness=42.0,
            atr=35.0,
            rvol=1.1,
            bb_width=0.03,
            passed=True,
            reason_code=None,
            config_version="v1",
            ts_utc=datetime(2026, 12, 3, 9, 30, tzinfo=IST),
        )


def test_gate_rejects_invalid_config_version() -> None:
    """GateSnapshot requires config_version matching ^v[0-9]+$."""
    with pytest.raises(ValidationError):
        GateSnapshot(
            symbol="PAXGUSD",
            mode="swing",
            adx=31.0,
            choppiness=35.0,
            atr=12.0,
            rvol=1.3,
            bb_width=0.025,
            passed=True,
            reason_code=None,
            config_version="1.0",
            ts_utc=UTC_NOW,
        )


def test_regime_valid() -> None:
    """Regime validates a valid trending state."""
    reg = Regime(
        symbol="ETHUSD",
        mode="intraday",
        regime="TRENDING",
        adx_value=29.4,
        hysteresis_state="TREND_ACTIVE",
        upper_tf_regime="TRENDING",
        mtf_aligned=True,
        ts_utc=UTC_NOW,
    )
    assert reg.regime == "TRENDING"
    assert reg.mtf_aligned is True


def test_regime_rejects_invalid_regime_name() -> None:
    """Regime rejects values outside RegimeType."""
    with pytest.raises(ValidationError):
        Regime.model_validate(
            {
                "symbol": "ETHUSD",
                "mode": "intraday",
                "regime": "SIDEWAYS",
                "adx_value": 20.0,
                "hysteresis_state": "NEUTRAL",
                "upper_tf_regime": None,
                "mtf_aligned": False,
                "ts_utc": UTC_NOW,
            }
        )


def test_structure_long_valid() -> None:
    """StructureState accepts LONG signal with valid OB zone bounds."""
    struct = StructureState(
        symbol="ETHUSD",
        mode="intraday",
        signal="LONG",
        sweep_type="bullish",
        sweep_level=2450.5,
        ob_zone_high=2480.0,
        ob_zone_low=2460.0,
        confluence_score=0.85,
        reason_code=None,
        ts_utc=UTC_NOW,
    )
    assert struct.signal == "LONG"
    assert struct.ob_zone_low is not None
    assert struct.ob_zone_high is not None
    assert struct.ob_zone_low < struct.ob_zone_high


def test_structure_none_requires_reason() -> None:
    """StructureState rejects signal='NONE' without reason_code."""
    with pytest.raises(ValidationError, match="reason_code required"):
        StructureState(
            symbol="PAXGUSD",
            mode="swing",
            signal="NONE",
            confluence_score=0.2,
            reason_code=None,
            ts_utc=UTC_NOW,
        )


def test_structure_rejects_ob_low_ge_high() -> None:
    """StructureState rejects LONG/SHORT when ob_zone_low >= ob_zone_high."""
    with pytest.raises(ValidationError, match="ob_zone_low must be strictly less"):
        StructureState(
            symbol="ETHUSD",
            mode="scalping",
            signal="SHORT",
            sweep_type="bearish",
            sweep_level=2520.0,
            ob_zone_high=2500.0,
            ob_zone_low=2500.0,
            confluence_score=0.75,
            reason_code=None,
            ts_utc=UTC_NOW,
        )


def test_structure_rejects_naive_datetime() -> None:
    """StructureState rejects naive datetimes on ts_utc."""
    with pytest.raises(ValidationError, match="UTC"):
        StructureState(
            symbol="ETHUSD",
            mode="intraday",
            signal="NONE",
            confluence_score=0.1,
            reason_code=ReasonCode.STRUCTURE_NO_CONFLUENCE,
            ts_utc=datetime(2026, 12, 3, 4, 0),
        )
