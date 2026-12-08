"""Unit tests for Task 9.1a deterministic template advisory and DB persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from unittest.mock import AsyncMock, patch

import pytest

from shared.constants.reason_codes import ReasonCode
from shared.schemas.strategy_signal import StrategySignal
from shared.schemas.structure import StructureState
from worker.advisory.state import save_advisory
from worker.advisory.template import BEAR_VIEW_TEMPLATE_DISCLAIMER, build_template_advisory
from worker.cycle import _stage_advisory
from worker.risk.models import EligibleSignal, PortfolioRiskState, PositionIntent, ProductInfo
from worker.strategy.regime import RegimeClassification, RegimeDirection

pytestmark = pytest.mark.unit


def _make_intent(
    *,
    symbol: str = "BTCUSD",
    side: Literal["LONG", "SHORT"] = "LONG",
    entry: str = "85000",
    sl: str = "83800",
    tp: str = "87540",
) -> PositionIntent:
    return PositionIntent(
        symbol=symbol,
        mode="swing",
        side=side,
        qty=1,
        entry_price_usd=Decimal(entry),
        sl_price_usd=Decimal(sl),
        tp_price_usd=Decimal(tp),
        sl_distance_pct=Decimal("0.014118"),
        tp_distance_pct=Decimal("0.029882"),
        position_notional_inr=Decimal("7225"),
        risk_amount_inr=Decimal("102"),
        leverage=Decimal("0.7225"),
        kelly_fraction_used=Decimal("0.175"),
        config_version="v1",
        ts_utc=datetime(2026, 12, 7, 15, 0, tzinfo=UTC),
    )


def _make_regime(
    *,
    symbol: str = "BTCUSD",
    regime: Literal["TRENDING", "RANGING", "HIGH_VOLATILITY", "NO_TRADE_ZONE"] = "TRENDING",
    direction: RegimeDirection = "UP",
) -> RegimeClassification:
    return RegimeClassification(
        symbol=symbol,
        mode="swing",
        regime=regime,
        direction=direction,
        adx_value=28.4,
        atr_ratio=1.1,
        ema200_slope=0.008,
        hysteresis_state="TREND_ACTIVE",
        mtf_aligned=True,
    )


def _make_structure(
    *,
    symbol: str = "BTCUSD",
    confluence_score: float = 0.85,
) -> StructureState:
    return StructureState(
        symbol=symbol,
        mode="swing",
        signal="LONG",
        sweep_type="bullish",
        sweep_level=83500.0,
        ob_zone_low=84200.0,
        ob_zone_high=84800.0,
        confluence_score=confluence_score,
        reason_code=None,
        ts_utc=datetime(2026, 12, 7, 15, 0, tzinfo=UTC),
    )


def _make_eligible(*, symbol: str = "BTCUSD", funding_rate: str = "0.0008") -> EligibleSignal:
    ts = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
    return EligibleSignal(
        original_signal=StrategySignal(
            signal="LONG",
            confidence=0.85,
            reason_code=None,
            strategy_mode="swing",
            config_version="v1",
            ts_utc=ts,
        ),
        product=ProductInfo(
            product_id=27,
            symbol=symbol,
            contract_value=Decimal("0.001"),
            min_trade_size=1,
            tick_size=Decimal("0.5"),
            max_leverage=Decimal("50"),
        ),
        lot_notional_inr=Decimal("7225"),
        sl_amount_inr=Decimal("102"),
        reason_code=None,
        detail="eligible",
        funding_rate_8h=Decimal(funding_rate),
        funding_adjusted=Decimal(funding_rate) != 0,
    )


def _make_risk_state() -> PortfolioRiskState:
    return PortfolioRiskState(
        starting_equity_inr=Decimal("10000"),
        current_equity_inr=Decimal("10000"),
        peak_equity_inr=Decimal("10330.58"),
        cumulative_pnl_inr=Decimal("0"),
        daily_pnl_inr=Decimal("0"),
        weekly_pnl_inr=Decimal("0"),
        cumulative_dd_pct=Decimal("-0.032"),
        daily_dd_pct=Decimal("0"),
        weekly_dd_pct=Decimal("0"),
        computed_at=datetime(2026, 12, 7, 15, 0, tzinfo=UTC),
    )


def test_template_long_advisory_metadata_and_summary() -> None:
    """LONG advisory sets TRADE, deterministic_template, p0, fallback_used=True, and LONG."""
    adv = build_template_advisory(
        _make_intent(side="LONG"),
        _make_regime(),
        _make_structure(),
        _make_eligible(),
        _make_risk_state(),
    )
    assert adv.decision == "TRADE"
    assert adv.provider == "deterministic_template"
    assert adv.prompt_version == "p0"
    assert adv.fallback_used is True
    assert "LONG BTCUSD swing @ $85000, qty=1" in adv.summary


def test_template_short_advisory_summary_contains_short() -> None:
    """SHORT advisory clearly reflects SHORT side in summary and risk_note."""
    adv = build_template_advisory(
        _make_intent(side="SHORT", entry="85000", sl="86200", tp="82500"),
        _make_regime(direction="DOWN"),
        _make_structure(),
        _make_eligible(),
        _make_risk_state(),
    )
    assert adv.summary.startswith("SHORT BTCUSD")
    assert adv.risk_note is not None and "SHORT 1 contract(s)" in adv.risk_note


def test_bull_view_includes_regime_sweep_and_ob() -> None:
    """bull_view renders regime label, ADX, EMA200 slope, sweep level, and OB bounds."""
    adv = build_template_advisory(
        _make_intent(),
        _make_regime(),
        _make_structure(),
        _make_eligible(),
        _make_risk_state(),
    )
    assert adv.bull_view is not None
    assert "TRENDING_UP (ADX 28.4, EMA200 slope +0.80%)" in adv.bull_view
    assert "bullish sweep at $83500.0" in adv.bull_view
    assert "unmitigated OB $84200.0-$84800.0" in adv.bull_view


def test_confidence_high_medium_low_mapping() -> None:
    """Strict 0.8 and 0.6 boundaries map to high (>0.8), medium (>=0.6), and low (<0.6)."""
    high = build_template_advisory(
        _make_intent(), _make_regime(), _make_structure(confluence_score=0.81), None, None
    )
    medium_top = build_template_advisory(
        _make_intent(), _make_regime(), _make_structure(confluence_score=0.80), None, None
    )
    medium_bot = build_template_advisory(
        _make_intent(), _make_regime(), _make_structure(confluence_score=0.60), None, None
    )
    low = build_template_advisory(
        _make_intent(), _make_regime(), _make_structure(confluence_score=0.59), None, None
    )

    assert "0.81 (high)" in (high.bull_view or "")
    assert "0.80 (medium)" in (medium_top.bull_view or "")
    assert "0.60 (medium)" in (medium_bot.bull_view or "")
    assert "0.59 (low)" in (low.bull_view or "")


def test_bear_view_template_disclaimer() -> None:
    """bear_view always uses explicit deterministic-mode disclaimer."""
    adv = build_template_advisory(
        _make_intent(), _make_regime(), _make_structure(), _make_eligible(), _make_risk_state()
    )
    assert adv.bear_view == BEAR_VIEW_TEMPLATE_DISCLAIMER


def test_risk_note_includes_risk_dd_funding_and_watch() -> None:
    """risk_note carries INR risk, portfolio DD, funding note, and ADX < 20 watch rule."""
    adv = build_template_advisory(
        _make_intent(),
        _make_regime(),
        _make_structure(),
        _make_eligible(funding_rate="0.0008"),
        _make_risk_state(),
    )
    note = adv.risk_note or ""
    assert "Risk ₹102.00 (1.02% of ₹10000.00 equity)" in note
    assert "Portfolio DD -3.20% (limit 15%)." in note
    assert "Funding-adjusted (8h rate +0.0800%)." in note
    assert "Watch: If ADX drops below 20" in note


def test_regime_flat_and_missing_context_graceful_fallbacks() -> None:
    """FLAT regime omits direction suffix; missing regime/structure yield UNKNOWN/unknown."""
    flat_adv = build_template_advisory(
        _make_intent(),
        _make_regime(regime="RANGING", direction="FLAT"),
        None,
        None,
        None,
    )
    assert "RANGING (ADX 28.4" in (flat_adv.bull_view or "")
    assert "RANGING_FLAT" not in (flat_adv.bull_view or "")
    assert "Confluence: unknown" in (flat_adv.bull_view or "")

    missing_regime_adv = build_template_advisory(_make_intent(), None, None, None, None)
    assert "UNKNOWN +" in missing_regime_adv.summary
    assert "regime unavailable" in (missing_regime_adv.bull_view or "")


async def test_save_advisory_inserts_row() -> None:
    """save_advisory executes parameterized INSERT INTO advisories."""
    adv = build_template_advisory(
        _make_intent(), _make_regime(), _make_structure(), _make_eligible(), _make_risk_state()
    )
    with patch("worker.advisory.state.execute", AsyncMock(return_value="INSERT 0 1")) as mock_exec:
        await save_advisory(adv)

    mock_exec.assert_awaited_once()
    sql, *params = mock_exec.call_args.args
    assert "INSERT INTO advisories" in sql
    assert params[0] == "BTCUSD"
    assert params[2] == "TRADE"
    assert params[7] == "deterministic_template"
    assert params[8] == "p0"
    assert params[9] is True


async def test_save_advisory_db_error_fail_soft() -> None:
    """DB error inside save_advisory logs WARNING and does not raise."""
    adv = build_template_advisory(_make_intent(), _make_regime(), _make_structure(), None, None)
    with (
        patch("worker.advisory.state.execute", AsyncMock(side_effect=RuntimeError("db down"))),
        patch("worker.advisory.state.logger.warning") as mock_warn,
    ):
        await save_advisory(adv)

    mock_warn.assert_called_once()
    assert mock_warn.call_args.args[0] == "save_advisory_failed"


async def test_stage_advisory_builds_per_intent_and_passes_kwargs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_stage_advisory matches optional context kwargs by symbol and persists per intent."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", "")
    btc_intent = _make_intent(symbol="BTCUSD")
    eth_intent = _make_intent(symbol="ETHUSD", entry="3000", sl="2900", tp="3200")
    btc_regime = _make_regime(symbol="BTCUSD")
    eth_regime = _make_regime(symbol="ETHUSD", direction="DOWN")
    btc_struct = _make_structure(symbol="BTCUSD", confluence_score=0.9)
    eth_struct = _make_structure(symbol="ETHUSD", confluence_score=0.7)
    eth_elig = _make_eligible(symbol="ETHUSD", funding_rate="0.0010")
    risk = _make_risk_state()

    with (
        patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock()) as mock_risk_fetch,
    ):
        advisories = await _stage_advisory(
            "swing",
            [btc_intent, eth_intent],
            aligned_classifications=[btc_regime, eth_regime],
            structures=[btc_struct, eth_struct],
            eligible_signals=[eth_elig],
            risk_state=risk,
        )

    assert len(advisories) == 2
    assert advisories[0].symbol == "BTCUSD"
    assert "0.90 (high)" in (advisories[0].bull_view or "")
    assert advisories[1].symbol == "ETHUSD"
    assert "TRENDING_DOWN" in (advisories[1].bull_view or "")
    assert "0.70 (medium)" in (advisories[1].bull_view or "")
    assert "Funding-adjusted" in (advisories[1].risk_note or "")
    assert mock_save.await_count == 2
    mock_risk_fetch.assert_not_awaited()


async def test_stage_advisory_empty_intents_no_db_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty approved intents skips both compute_portfolio_risk_state and save_advisory."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", "")
    with (
        patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
        patch("worker.cycle.compute_portfolio_risk_state", AsyncMock()) as mock_risk_fetch,
    ):
        advisories = await _stage_advisory("swing", [])

    assert advisories == []
    mock_save.assert_not_awaited()
    mock_risk_fetch.assert_not_awaited()


def test_advisory_handles_none_structure_with_reason_code() -> None:
    """StructureState(signal='NONE') yields 'no structure' clauses cleanly."""
    none_struct = StructureState(
        symbol="BTCUSD",
        mode="swing",
        signal="NONE",
        confluence_score=0.4,
        reason_code=ReasonCode.STRUCTURE_NO_CONFLUENCE,
        ts_utc=datetime(2026, 12, 7, 15, 0, tzinfo=UTC),
    )
    adv = build_template_advisory(_make_intent(), _make_regime(), none_struct, None, None)
    assert "no structure, no structure" in (adv.bull_view or "")
    assert "0.40 (low)" in (adv.bull_view or "")
