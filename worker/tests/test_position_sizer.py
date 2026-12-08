"""Unit and integration tests for Task 8.2 Kelly + ATR contract-risk position sizer."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import USDT_INR_RATE
from shared.logging_config import configure_logging
from shared.schemas.aliases import Mode
from shared.schemas.candle import Candle
from shared.schemas.strategy_config import (
    AdvisoryConfig,
    GateConfig,
    RegimeConfig,
    RiskConfig,
    StrategyConfig,
    StructureConfig,
)
from shared.schemas.strategy_signal import StrategySignal
from worker.cycle import _stage_sizing
from worker.data.candle_buffer import CandleBuffer
from worker.risk.models import EligibleSignal, ProductInfo
from worker.risk.position_sizer import compute_position_size


def _make_cfg(
    mode: Mode = "scalping",
    *,
    atr_sl_multiplier: float = 1.2,
    atr_tp_multiplier: float = 2.4,
    kelly_fraction: float = 0.5,
    leverage_max: float = 5.0,
    risk_per_trade_pct: float = 0.015,
    expected_hold_hours: float = 0.5,
) -> StrategyConfig:
    """Construct immutable StrategyConfig for deterministic position sizer tests."""
    tf_map: dict[Mode, tuple[str, int]] = {
        "scalping": ("5m", 60),
        "intraday": ("15m", 180),
        "swing": ("1h", 600),
    }
    timeframe, cycle_seconds = tf_map[mode]
    return StrategyConfig(
        config_version="v1",
        mode=mode,
        timeframe=timeframe,
        cycle_seconds=cycle_seconds,
        advisory=AdvisoryConfig(llm_budget_seconds=45, llm_calls_per_day_max=25),
        gate=GateConfig(
            adx_min=20,
            choppiness_max=60,
            atr_ratio_min=0.8,
            rvol_min=1.0,
            bb_width_min=0.005,
        ),
        regime=RegimeConfig(
            adx_trend_entry=25,
            adx_trend_exit=20,
            atr_compressed_threshold=0.8,
            atr_high_vol_threshold=1.5,
            ema_period=200,
            ema_slope_threshold=0.005,
        ),
        risk=RiskConfig(
            atr_sl_multiplier=atr_sl_multiplier,
            atr_tp_multiplier=atr_tp_multiplier,
            expected_hold_hours=expected_hold_hours,
            kelly_fraction=kelly_fraction,
            leverage_max=leverage_max,
            risk_per_trade_pct=risk_per_trade_pct,
        ),
        structure=StructureConfig(
            sweep_lookback=20,
            ob_lookback=5,
            zone_mode="body",
            confluence_min_score=0.6,
        ),
    )


def _product(
    symbol: str,
    *,
    product_id: int = 27,
    contract_value: str,
    min_trade_size: int = 1,
    tick_size: str = "0.5",
    max_leverage: str = "50",
) -> ProductInfo:
    """Construct frozen ProductInfo."""
    return ProductInfo(
        product_id=product_id,
        symbol=symbol,
        contract_value=Decimal(contract_value),
        min_trade_size=min_trade_size,
        tick_size=Decimal(tick_size),
        max_leverage=Decimal(max_leverage),
    )


def test_reference_btc_scalping_math() -> None:
    """Hand-verified BTC scalping case: 1 contract, ₹102 actual risk, 0.7225x leverage."""
    cfg = _make_cfg("scalping", atr_sl_multiplier=1.2, atr_tp_multiplier=2.4)
    btc = _product("BTCUSD", contract_value="0.001", min_trade_size=1, tick_size="0.5")

    intent, reason, detail = compute_position_size(
        "BTCUSD",
        "LONG",
        cfg,
        btc,
        entry_price_usd=Decimal("85000"),
        atr_usd=Decimal("1000"),
        equity_inr=Decimal("10000"),
    )

    assert reason is None, detail
    assert intent is not None
    assert intent.qty == 1
    assert intent.sl_price_usd == Decimal("83800.0")
    assert intent.tp_price_usd == Decimal("87400.0")
    assert intent.risk_amount_inr == Decimal("102.000")
    assert intent.position_notional_inr == Decimal("7225.000")
    assert intent.leverage == Decimal("0.7225")
    assert intent.kelly_fraction_used == Decimal("0.0875")


def test_reference_eth_intraday_math() -> None:
    """Hand-verified ETH intraday case: qty=2, ₹127.50 actual risk."""
    cfg = _make_cfg(
        "intraday",
        atr_sl_multiplier=1.5,
        atr_tp_multiplier=3.0,
        expected_hold_hours=2.0,
    )
    eth = _product("ETHUSD", contract_value="0.01", min_trade_size=1, tick_size="0.05")

    intent, reason, _ = compute_position_size(
        "ETHUSD",
        "LONG",
        cfg,
        eth,
        entry_price_usd=Decimal("3500"),
        atr_usd=Decimal("50"),
        equity_inr=Decimal("10000"),
    )

    assert reason is None
    assert intent is not None
    assert intent.qty == 2
    assert intent.sl_price_usd == Decimal("3425.00")
    assert intent.tp_price_usd == Decimal("3650.00")
    assert intent.risk_amount_inr == Decimal("127.5000")


def test_reference_paxg_swing_math() -> None:
    """Hand-verified PAXG swing case: qty=29, notional=6162.5 INR, leverage <= 5x."""
    cfg = _make_cfg(
        "swing",
        atr_sl_multiplier=2.0,
        atr_tp_multiplier=4.0,
        expected_hold_hours=24.0,
    )
    paxg = _product("PAXGUSD", contract_value="0.001", min_trade_size=1, tick_size="0.1")

    intent, reason, _ = compute_position_size(
        "PAXGUSD",
        "LONG",
        cfg,
        paxg,
        entry_price_usd=Decimal("2500"),
        atr_usd=Decimal("30"),
        equity_inr=Decimal("10000"),
    )

    assert reason is None
    assert intent is not None
    assert intent.qty == 29
    assert intent.risk_amount_inr == Decimal("147.9000")
    assert intent.position_notional_inr == Decimal("6162.5000")
    assert intent.leverage == Decimal("0.61625")


def test_sl_too_tight_rejected() -> None:
    """SL distance < MIN_SL_PCT (0.001) rejects with RISK_LIMIT_EXCEEDED."""
    cfg = _make_cfg("scalping", atr_sl_multiplier=1.2, atr_tp_multiplier=2.4)
    eth = _product("ETHUSD", contract_value="0.01", tick_size="0.05")

    intent, reason, _ = compute_position_size(
        "ETHUSD",
        "LONG",
        cfg,
        eth,
        entry_price_usd=Decimal("1000"),
        atr_usd=Decimal("0.5"),
        equity_inr=Decimal("10000"),
    )

    assert intent is None
    assert reason == ReasonCode.RISK_LIMIT_EXCEEDED


def test_sl_too_wide_rejected() -> None:
    """SL distance > MAX_SL_PCT (0.05) rejects with RISK_LIMIT_EXCEEDED."""
    cfg = _make_cfg("scalping", atr_sl_multiplier=1.2, atr_tp_multiplier=2.4)
    eth = _product("ETHUSD", contract_value="0.01", tick_size="0.05")

    intent, reason, _ = compute_position_size(
        "ETHUSD",
        "LONG",
        cfg,
        eth,
        entry_price_usd=Decimal("1000"),
        atr_usd=Decimal("100"),
        equity_inr=Decimal("10000"),
    )

    assert intent is None
    assert reason == ReasonCode.RISK_LIMIT_EXCEEDED


def test_zero_or_negative_sl_price_rejected() -> None:
    """Non-positive raw SL/TP or non-positive inputs fail closed with RISK_LIMIT_EXCEEDED."""
    cfg = _make_cfg("swing", atr_sl_multiplier=2.0, atr_tp_multiplier=4.0)
    eth = _product("ETHUSD", contract_value="0.01", tick_size="0.05")

    neg_sl, reason_neg, _ = compute_position_size(
        "ETHUSD",
        "LONG",
        cfg,
        eth,
        entry_price_usd=Decimal("1500"),
        atr_usd=Decimal("1000"),
        equity_inr=Decimal("10000"),
    )
    zero_atr, reason_zero, _ = compute_position_size(
        "ETHUSD",
        "LONG",
        cfg,
        eth,
        entry_price_usd=Decimal("1500"),
        atr_usd=Decimal("0"),
        equity_inr=Decimal("10000"),
    )

    assert neg_sl is None and reason_neg == ReasonCode.RISK_LIMIT_EXCEEDED
    assert zero_atr is None and reason_zero == ReasonCode.RISK_LIMIT_EXCEEDED


def test_long_and_short_bracket_geometry_post_tick() -> None:
    """LONG enforces sl < entry < tp; SHORT enforces tp < entry < sl post-tick."""
    cfg = _make_cfg("intraday", atr_sl_multiplier=1.5, atr_tp_multiplier=3.0)
    eth = _product("ETHUSD", contract_value="0.01", tick_size="0.1")

    long_intent, _, _ = compute_position_size(
        "ETHUSD", "LONG", cfg, eth, Decimal("3000.03"), Decimal("30"), Decimal("10000")
    )
    short_intent, _, _ = compute_position_size(
        "ETHUSD", "SHORT", cfg, eth, Decimal("3000.03"), Decimal("30"), Decimal("10000")
    )

    assert long_intent is not None
    assert long_intent.sl_price_usd < long_intent.entry_price_usd < long_intent.tp_price_usd
    assert short_intent is not None
    assert short_intent.tp_price_usd < short_intent.entry_price_usd < short_intent.sl_price_usd


def test_long_and_short_sl_rounded_away_from_entry() -> None:
    """Catch A: LONG SL floors, SHORT SL ceilings, and sl_distance recomputes post-tick."""
    cfg = _make_cfg("scalping", atr_sl_multiplier=1.2, atr_tp_multiplier=2.4)
    prod = _product("ETHUSD", contract_value="0.01", tick_size="0.5")

    # entry=100.0, raw_sl dist=1.2 -> LONG raw_sl=98.8 -> 98.5; SHORT 101.2 -> 101.5
    long_intent, _, _ = compute_position_size(
        "ETHUSD", "LONG", cfg, prod, Decimal("100.0"), Decimal("1.0"), Decimal("10000")
    )
    short_intent, _, _ = compute_position_size(
        "ETHUSD", "SHORT", cfg, prod, Decimal("100.0"), Decimal("1.0"), Decimal("10000")
    )

    assert long_intent is not None
    assert long_intent.sl_price_usd == Decimal("98.5")
    assert long_intent.sl_distance_pct == Decimal("0.015")
    assert short_intent is not None
    assert short_intent.sl_price_usd == Decimal("101.5")
    assert short_intent.sl_distance_pct == Decimal("0.015")


def test_2pct_and_yaml_risk_caps_bind_correctly() -> None:
    """Effective risk budget honors YAML risk_per_trade_pct capped by 2%."""
    cfg_2pct = _make_cfg("scalping", risk_per_trade_pct=0.02)
    cfg_1pct = _make_cfg("scalping", risk_per_trade_pct=0.01)
    eth = _product("ETHUSD", contract_value="0.01", tick_size="0.05")

    # sl_dist = 75 -> per_contract_risk = 63.75. At 2% (200) -> 3 qty; at 1% (100) -> 1 qty.
    intent_2, _, _ = compute_position_size(
        "ETHUSD", "LONG", cfg_2pct, eth, Decimal("3000"), Decimal("62.5"), Decimal("10000")
    )
    intent_1, _, _ = compute_position_size(
        "ETHUSD", "LONG", cfg_1pct, eth, Decimal("3000"), Decimal("62.5"), Decimal("10000")
    )

    assert intent_2 is not None and intent_2.qty == 3
    assert intent_1 is not None and intent_1.qty == 1


def test_kelly_negative_expectancy_rejected() -> None:
    """f* <= 0 (b=1.1 with p=0.45 gives f*=-0.05) rejects with RISK_LIMIT_EXCEEDED."""
    cfg = _make_cfg("scalping", atr_sl_multiplier=1.0, atr_tp_multiplier=1.1)
    eth = _product("ETHUSD", contract_value="0.01", tick_size="0.05")

    intent, reason, detail = compute_position_size(
        "ETHUSD", "LONG", cfg, eth, Decimal("3000"), Decimal("50"), Decimal("10000")
    )

    assert intent is None
    assert reason == ReasonCode.RISK_LIMIT_EXCEEDED
    assert "negative expectancy" in detail


def test_kelly_binds_when_edge_smaller_than_risk_cap() -> None:
    """Weak positive edge (b=1.3 -> half-Kelly ~0.01346 < 0.015) binds below 1.5% risk."""
    cfg = _make_cfg("scalping", atr_sl_multiplier=1.0, atr_tp_multiplier=1.3)
    eth = _product("ETHUSD", contract_value="0.01", tick_size="0.05")

    intent, reason, _ = compute_position_size(
        "ETHUSD", "LONG", cfg, eth, Decimal("3000"), Decimal("50"), Decimal("10000")
    )

    assert reason is None
    assert intent is not None
    assert intent.kelly_fraction_used < Decimal("0.015")
    assert intent.risk_amount_inr <= Decimal("10000") * intent.kelly_fraction_used


def test_qty_floor_to_min_trade_size_and_zero_rejects() -> None:
    """qty floors to min_trade_size multiple and rejects with LOT_TOO_LARGE when 0."""
    cfg = _make_cfg("scalping")
    eth_multi = _product("ETHUSD", contract_value="0.01", min_trade_size=5, tick_size="0.05")
    btc_huge = _product("BTCUSD", contract_value="0.002", min_trade_size=1, tick_size="0.5")

    # ETH: sl=60, per_contract_risk=51 -> raw_qty = 150/51 = 2.94 < min_trade_size=5 -> 0
    zero_multi, reason_multi, _ = compute_position_size(
        "ETHUSD", "LONG", cfg, eth_multi, Decimal("3000"), Decimal("50"), Decimal("10000")
    )
    # With equity=30000 -> budget=450 -> raw_qty = 8.82 -> floors to 5!
    ok_multi, reason_ok, _ = compute_position_size(
        "ETHUSD", "LONG", cfg, eth_multi, Decimal("3000"), Decimal("50"), Decimal("30000")
    )
    btc_zero, reason_btc, _ = compute_position_size(
        "BTCUSD", "LONG", cfg, btc_huge, Decimal("85000"), Decimal("1000"), Decimal("10000")
    )

    assert zero_multi is None and reason_multi == ReasonCode.LOT_TOO_LARGE
    assert ok_multi is not None and ok_multi.qty == 5 and reason_ok is None
    assert btc_zero is None and reason_btc == ReasonCode.LOT_TOO_LARGE


def test_leverage_cap_reduces_qty_and_zero_rejects() -> None:
    """5x leverage cap trims large tight-SL qty and rejects if min lot exceeds 5x."""
    cfg = _make_cfg("scalping", atr_sl_multiplier=1.0, atr_tp_multiplier=2.0, leverage_max=5.0)
    # entry=3000, atr=5 -> sl_pct=0.00167 (valid), per_contract_risk=4.25 -> raw_qty=35
    # 35 * 0.01 * 3000 * 85 = 89250 (8.925x > 5x)! Max 5x notional=50000 -> max_qty=19!
    eth = _product("ETHUSD", contract_value="0.01", min_trade_size=1, tick_size="0.05")
    trimmed, reason, _ = compute_position_size(
        "ETHUSD", "LONG", cfg, eth, Decimal("3000"), Decimal("5"), Decimal("10000")
    )

    assert reason is None
    assert trimmed is not None
    assert trimmed.qty == 19
    assert trimmed.leverage <= Decimal("5")

    # Huge min_trade_size exceeding 5x equity rejects as LOT_TOO_LARGE
    huge_min = _product("BTCUSD", contract_value="0.01", min_trade_size=1, tick_size="0.5")
    rejected, reason_rej, _ = compute_position_size(
        "BTCUSD", "LONG", cfg, huge_min, Decimal("85000"), Decimal("100"), Decimal("10000")
    )
    assert rejected is None and reason_rej == ReasonCode.LOT_TOO_LARGE


def test_funding_adjusts_tp_using_real_atr_tp_not_placeholder() -> None:
    """Catch B: funding adjustment adds to real ATR tp_pct (not 8.1b-ii placeholder)."""
    cfg = _make_cfg(
        "swing",
        atr_sl_multiplier=2.0,
        atr_tp_multiplier=4.0,
        expected_hold_hours=24.0,
    )
    eth = _product("ETHUSD", contract_value="0.01", tick_size="0.05")

    base, _, _ = compute_position_size(
        "ETHUSD",
        "LONG",
        cfg,
        eth,
        Decimal("3000"),
        Decimal("30"),
        Decimal("10000"),
        funding_rate_8h=Decimal("0.0002"),
    )
    adj, _, _ = compute_position_size(
        "ETHUSD",
        "LONG",
        cfg,
        eth,
        Decimal("3000"),
        Decimal("30"),
        Decimal("10000"),
        funding_rate_8h=Decimal("0.001"),
    )

    assert base is not None and adj is not None
    # Real ATR tp_pct = 0.04; 24h hold with 0.001 funding adds 3 * 0.001 = 0.003 -> 0.043!
    assert base.tp_price_usd == Decimal("3120.00")
    assert adj.tp_price_usd == Decimal("3129.00")
    assert adj.tp_distance_pct == Decimal("0.043")


def test_entry_unrounded_actual_risk_decimal_and_frozen() -> None:
    """Catch C & D: entry unrounded, actual risk <= budget, all money fields Decimal, frozen."""
    cfg = _make_cfg("scalping")
    btc = _product("BTCUSD", contract_value="0.001", tick_size="0.5")

    intent, reason, _ = compute_position_size(
        "BTCUSD",
        "LONG",
        cfg,
        btc,
        entry_price_usd=Decimal("85000.123"),
        atr_usd=Decimal("1000"),
        equity_inr=Decimal("10000"),
    )

    assert reason is None
    assert intent is not None
    assert intent.entry_price_usd == Decimal("85000.123")
    expected_risk = (
        Decimal(intent.qty)
        * btc.contract_value
        * abs(intent.entry_price_usd - intent.sl_price_usd)
        * USDT_INR_RATE
    )
    assert intent.risk_amount_inr == expected_risk
    assert intent.risk_amount_inr <= Decimal("150")
    assert isinstance(intent.position_notional_inr, Decimal)
    assert isinstance(intent.risk_amount_inr, Decimal)
    assert isinstance(intent.leverage, Decimal)
    assert isinstance(intent.kelly_fraction_used, Decimal)
    with pytest.raises((TypeError, ValidationError)):
        intent.qty = 99


async def test_stage_sizing_cycle_integration() -> None:
    """_stage_sizing reads CandleBuffer + ATR and logs intents_count / rejected_count."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    eth_product = _product("ETHUSD", contract_value="0.01", tick_size="0.05")
    sig = StrategySignal(
        signal="LONG",
        confidence=0.85,
        reason_code=None,
        strategy_mode="swing",
        config_version="v1",
        ts_utc=datetime(2026, 12, 7, 0, 0, tzinfo=UTC),
    )
    elig = EligibleSignal(
        original_signal=sig,
        product=eth_product,
        lot_notional_inr=Decimal("2550"),
        sl_amount_inr=Decimal("51"),
        reason_code=None,
        detail="eligible",
        funding_rate_8h=Decimal("0"),
    )
    bar = Candle(
        symbol="ETHUSD",
        timeframe="1h",
        ts_utc=datetime(2026, 12, 7, 0, 0, tzinfo=UTC),
        open=2990.0,
        high=3010.0,
        low=2980.0,
        close=3000.0,
        volume=100.0,
    )
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=[bar])

    with (
        patch("worker.cycle.get_default_buffer", return_value=mock_buf),
        patch("worker.cycle.compute_indicators", return_value={"atr": 30.0}),
    ):
        intents = await _stage_sizing("swing", [elig])

    assert len(intents) == 1
    assert intents[0].qty == 2
    assert intents[0].symbol == "ETHUSD"
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(
        e.get("event") == "cycle_stage"
        and e.get("stage") == "sizing"
        and e.get("intents_count") == 1
        for e in logs
    )
