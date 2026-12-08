"""Unit tests for Task 8.1a per-signal instrument eligibility checks."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import USDT_INR_RATE
from shared.schemas.aliases import Mode
from shared.schemas.candle import Candle
from shared.schemas.strategy_signal import StrategySignal
from worker.cycle import _stage_eligibility
from worker.data.candle_buffer import CandleBuffer
from worker.data.rest_client import DeltaRestClient
from worker.risk.eligibility import check_instrument_eligibility
from worker.risk.models import ProductInfo
from worker.risk.startup_products import DISABLED_SYMBOLS, PRODUCT_REGISTRY


@pytest.fixture(autouse=True)
def _clean_disabled_symbols() -> Iterator[None]:
    """Ensure DISABLED_SYMBOLS and PRODUCT_REGISTRY start and end clean per test."""
    PRODUCT_REGISTRY.clear()
    DISABLED_SYMBOLS.clear()
    try:
        yield
    finally:
        PRODUCT_REGISTRY.clear()
        DISABLED_SYMBOLS.clear()


def _signal(mode: Mode = "swing") -> StrategySignal:
    """Build valid StrategySignal for eligibility tests."""
    return StrategySignal(
        signal="LONG",
        confidence=0.85,
        reason_code=None,
        strategy_mode=mode,
        config_version="v1",
        ts_utc=datetime(2026, 12, 7, 0, 0, tzinfo=UTC),
    )


def _product(
    symbol: str = "ETHUSD",
    *,
    product_id: int = 1699,
    contract_value: str = "0.01",
    min_trade_size: int = 1,
    tick_size: str = "0.1",
    max_leverage: str = "50",
) -> ProductInfo:
    """Build frozen ProductInfo with Decimal specifications."""
    return ProductInfo(
        product_id=product_id,
        symbol=symbol,
        contract_value=Decimal(contract_value),
        min_trade_size=min_trade_size,
        tick_size=Decimal(tick_size),
        max_leverage=Decimal(max_leverage),
    )


def test_eligible_when_all_checks_pass() -> None:
    """Signal passes when enabled, within SL risk budget, and no conflicting position."""
    result = check_instrument_eligibility(
        "ETHUSD",
        _signal("swing"),
        _product("ETHUSD", contract_value="0.01"),
        Decimal("3000"),
        Decimal("0.02"),
    )

    assert result.reason_code is None
    assert result.detail == "eligible"
    assert result.lot_notional_inr == Decimal("2550.00")
    assert result.sl_amount_inr == Decimal("51.0000")


def test_paxg_blocked_when_in_disabled_set() -> None:
    """Symbol in DISABLED_SYMBOLS is blocked with PAXG_DISABLED_AT_STARTUP."""
    DISABLED_SYMBOLS.add("PAXGUSD")
    result = check_instrument_eligibility(
        "PAXGUSD",
        _signal("swing"),
        _product("PAXGUSD", contract_value="0.1"),
        Decimal("2500"),
        Decimal("0.02"),
    )

    assert result.reason_code == ReasonCode.PAXG_DISABLED_AT_STARTUP


def test_btc_blocked_when_sl_exceeds_budget() -> None:
    """BTC passes at 2% SL (144.5 <= 200) and blocks at 3% SL (216.75 > 200)."""
    btc = _product("BTCUSD", contract_value="0.001", min_trade_size=1, tick_size="0.5")

    ok = check_instrument_eligibility(
        "BTCUSD",
        _signal("swing"),
        btc,
        Decimal("85000"),
        Decimal("0.02"),
    )
    blocked = check_instrument_eligibility(
        "BTCUSD",
        _signal("swing"),
        btc,
        Decimal("85000"),
        Decimal("0.03"),
    )

    assert ok.reason_code is None
    assert ok.sl_amount_inr == Decimal("144.50000")
    assert blocked.reason_code == ReasonCode.LOT_TOO_LARGE
    assert blocked.sl_amount_inr == Decimal("216.75000")


def test_eth_eligible_always_small_notional() -> None:
    """ETH with 0.01 contract_value comfortably fits inside ₹10k risk budget."""
    eth = _product("ETHUSD", contract_value="0.01", min_trade_size=1)
    result = check_instrument_eligibility(
        "ETHUSD",
        _signal("intraday"),
        eth,
        Decimal("3000"),
        Decimal("0.03"),
    )

    assert result.reason_code is None
    assert result.sl_amount_inr == Decimal("76.5000")


def test_mode_conflict_blocked() -> None:
    """Same symbol open in a different strategy mode returns MODE_CONFLICT_BLOCKED."""
    result = check_instrument_eligibility(
        "ETHUSD",
        _signal("swing"),
        _product("ETHUSD"),
        Decimal("3000"),
        Decimal("0.02"),
        current_positions=[{"symbol": "ETHUSD", "mode": "scalping"}],
    )

    assert result.reason_code == ReasonCode.MODE_CONFLICT_BLOCKED
    assert "scalping" in result.detail


def test_no_position_no_conflict() -> None:
    """Different symbol or matching mode in current_positions does not trigger conflict."""
    same_mode = check_instrument_eligibility(
        "ETHUSD",
        _signal("swing"),
        _product("ETHUSD"),
        Decimal("3000"),
        Decimal("0.02"),
        current_positions=[
            {"symbol": "BTCUSD", "mode": "scalping"},
            {"symbol": "ETHUSD", "mode": "swing"},
        ],
    )
    assert same_mode.reason_code is None


def test_models_are_frozen_immutable() -> None:
    """ProductInfo and EligibleSignal reject attribute mutation via frozen=True."""
    product = _product("ETHUSD")
    result = check_instrument_eligibility(
        "ETHUSD",
        _signal("swing"),
        product,
        Decimal("3000"),
        Decimal("0.02"),
    )

    with pytest.raises((TypeError, ValidationError)):
        product.min_trade_size = 5
    with pytest.raises((TypeError, ValidationError)):
        result.detail = "tampered"


def test_lot_notional_uses_correct_formula() -> None:
    """lot_notional_inr strictly equals min_trade_size * contract_value * price * USDT_INR_RATE."""
    eth = _product("ETHUSD", contract_value="0.01", min_trade_size=2)
    result = check_instrument_eligibility(
        "ETHUSD",
        _signal("swing"),
        eth,
        Decimal("3000"),
        Decimal("0.01"),
    )

    expected = Decimal("2") * Decimal("0.01") * Decimal("3000") * USDT_INR_RATE
    assert result.lot_notional_inr == expected
    assert result.sl_amount_inr == expected * Decimal("0.01")


def test_risk_budget_calculation_uses_risk_per_trade_pct_max() -> None:
    """Risk budget scales with equity_inr * RISK_PER_TRADE_PCT_MAX_DECIMAL (0.02)."""
    eth = _product("ETHUSD", contract_value="0.01", min_trade_size=1)
    # 2550 * 0.04 = 102 > 100 (equity=5000 * 0.02) -> blocked; equity=6000 -> 120 -> passes.
    blocked = check_instrument_eligibility(
        "ETHUSD",
        _signal("swing"),
        eth,
        Decimal("3000"),
        Decimal("0.04"),
        equity_inr=Decimal("5000"),
    )
    allowed = check_instrument_eligibility(
        "ETHUSD",
        _signal("swing"),
        eth,
        Decimal("3000"),
        Decimal("0.04"),
        equity_inr=Decimal("6000"),
    )

    assert blocked.reason_code == ReasonCode.LOT_TOO_LARGE
    assert allowed.reason_code is None


def test_disabled_symbol_skips_lot_check() -> None:
    """Disabled symbol returns PAXG_DISABLED_AT_STARTUP before computing lot notional."""
    DISABLED_SYMBOLS.add("PAXGUSD")
    result = check_instrument_eligibility(
        "PAXGUSD",
        _signal("swing"),
        _product("PAXGUSD", contract_value="10", min_trade_size=5),
        Decimal("999999"),
        Decimal("0.50"),
    )

    assert result.reason_code == ReasonCode.PAXG_DISABLED_AT_STARTUP
    assert result.lot_notional_inr == Decimal("0")
    assert result.sl_amount_inr == Decimal("0")


async def test_stage_eligibility_combines_lot_funding_and_correlation() -> None:
    """_stage_eligibility chains lot, funding TP uplift, and correlation cap checks."""
    eth_product = _product("ETHUSD", contract_value="0.01", min_trade_size=1)
    PRODUCT_REGISTRY["ETHUSD"] = eth_product
    candle = Candle(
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
    mock_buf.get_candles = MagicMock(return_value=[candle])
    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_funding_rate = AsyncMock(return_value=Decimal("0.001"))

    sig_pairs = [("ETHUSD", _signal("swing"))]
    with (
        patch("worker.cycle.get_default_buffer", return_value=mock_buf),
        patch("worker.cycle.get_default_rest_client", return_value=mock_rest),
        patch(
            "worker.cycle.compute_correlations",
            new=AsyncMock(return_value={"ETHUSD": {"BTCUSD": 0.85}}),
        ),
    ):
        passed = await _stage_eligibility("swing", sig_pairs, current_positions=[])
        blocked = await _stage_eligibility(
            "swing",
            sig_pairs,
            current_positions=[{"symbol": "BTCUSD", "mode": "swing"}],
        )

    assert len(passed) == 1
    assert passed[0].funding_adjusted is True
    assert passed[0].adjusted_tp_pct == Decimal("0.043")
    assert passed[0].correlation_risk_pct == Decimal("0.015")
    assert blocked == []
