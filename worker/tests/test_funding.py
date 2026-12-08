"""Unit tests for Task 8.1b-i 8h funding rate guard and Delta /v2/tickers conversion."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from pydantic import ValidationError

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import FUNDING_RATE_ABS_MAX_PCT
from shared.schemas.strategy_signal import StrategySignal
from worker.data.rest_client import DeltaRestClient
from worker.risk.funding import check_funding_rate
from worker.risk.models import EligibleSignal, ProductInfo


def test_funding_within_threshold_no_adjust() -> None:
    """Funding strictly below 0.0005 (0.05%) leaves TP unchanged."""
    reason, tp_pct, _ = check_funding_rate(
        "ETHUSD",
        Decimal("0.0002"),
        Decimal("24"),
        Decimal("0.03"),
    )
    assert reason is None
    assert tp_pct == Decimal("0.03")


def test_funding_at_exact_threshold_no_adjust() -> None:
    """Exact threshold |rate| == 0.0005 (0.05%) does NOT trigger adjustment."""
    reason, tp_pct, _ = check_funding_rate(
        "ETHUSD",
        FUNDING_RATE_ABS_MAX_PCT,
        Decimal("24"),
        Decimal("0.03"),
    )
    assert reason is None
    assert tp_pct == Decimal("0.03")


def test_funding_just_above_threshold_with_short_hold_no_adjust() -> None:
    """Rate > 0.05% with hold <= 4.0h skips adjustment."""
    reason, tp_pct, _ = check_funding_rate(
        "ETHUSD",
        Decimal("0.0006"),
        Decimal("4.0"),
        Decimal("0.03"),
    )
    assert reason is None
    assert tp_pct == Decimal("0.03")


def test_funding_above_threshold_with_long_hold_adjusts_tp() -> None:
    """Rate > 0.05% and hold > 4.0h triggers FUNDING_TP_ADJUSTED and raises TP."""
    reason, tp_pct, detail = check_funding_rate(
        "ETHUSD",
        Decimal("0.0006"),
        Decimal("6.0"),
        Decimal("0.03"),
    )
    assert reason == ReasonCode.FUNDING_TP_ADJUSTED
    assert tp_pct == Decimal("0.0306")
    assert "1 period(s)" in detail


def test_funding_negative_rate_also_adjusts() -> None:
    """Direction-agnostic v1 guard adjusts TP upward on negative funding via abs()."""
    reason, tp_pct, _ = check_funding_rate(
        "BTCUSD",
        Decimal("-0.0010"),
        Decimal("8.0"),
        Decimal("0.03"),
    )
    assert reason == ReasonCode.FUNDING_TP_ADJUSTED
    assert tp_pct == Decimal("0.0310")


def test_funding_multiple_periods_24h_3x() -> None:
    """24h expected hold spans ceil(24/8)=3 funding periods and adds 3x funding cost."""
    reason, tp_pct, detail = check_funding_rate(
        "ETHUSD",
        Decimal("0.0006"),
        Decimal("24.0"),
        Decimal("0.03"),
    )
    assert reason == ReasonCode.FUNDING_TP_ADJUSTED
    assert tp_pct == Decimal("0.0318")
    assert "3 period(s)" in detail


def test_funding_zero_rate() -> None:
    """Zero funding rate produces no adjustment even on 24h hold."""
    reason, tp_pct, _ = check_funding_rate(
        "PAXGUSD",
        Decimal("0"),
        Decimal("24.0"),
        Decimal("0.04"),
    )
    assert reason is None
    assert tp_pct == Decimal("0.04")


def test_funding_guard_negative_hold_raises() -> None:
    """Non-positive expected_hold_hours or current_tp_pct fails closed with ValueError."""
    with pytest.raises(ValueError, match="expected_hold_hours"):
        check_funding_rate("ETHUSD", Decimal("0.0006"), Decimal("-1"), Decimal("0.03"))
    with pytest.raises(ValueError, match="current_tp_pct"):
        check_funding_rate("ETHUSD", Decimal("0.0006"), Decimal("8"), Decimal("0"))


async def test_fetch_funding_rate_divides_by_100() -> None:
    """Delta percentage point funding_rate '0.05' converts to Decimal('0.0005')."""

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"success": True, "result": {"symbol": "ETHUSD", "funding_rate": "0.05"}},
        )

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        rest = DeltaRestClient(base_url="https://cdn-ind.testnet.deltaex.org", client=client)
        rate = await rest.fetch_funding_rate("ETHUSD")

    assert rate == Decimal("0.0005")


async def test_fetch_funding_rate_missing_field_raises() -> None:
    """Missing funding_rate field in /v2/tickers/{symbol} fails closed with ValueError."""

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "result": {"symbol": "ETHUSD"}})

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        rest = DeltaRestClient(base_url="https://cdn-ind.testnet.deltaex.org", client=client)
        with pytest.raises(ValueError, match="funding_rate missing"):
            await rest.fetch_funding_rate("ETHUSD")


async def test_fetch_funding_rate_units_bug_sanity_check() -> None:
    """Raw funding_rate='5.0' (5%, exceeding 1% sanity cap) raises ValueError."""

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"success": True, "result": {"symbol": "ETHUSD", "funding_rate": "5.0"}},
        )

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        rest = DeltaRestClient(base_url="https://cdn-ind.testnet.deltaex.org", client=client)
        with pytest.raises(ValueError, match="Sanity check failed"):
            await rest.fetch_funding_rate("ETHUSD")


def test_eligible_signal_rejects_percentage_point_funding_rate() -> None:
    """EligibleSignal validator rejects |funding_rate_8h| > 0.01 (percentage vs fraction)."""
    signal = StrategySignal(
        signal="LONG",
        confidence=0.85,
        reason_code=None,
        strategy_mode="swing",
        config_version="v1",
        ts_utc=datetime(2026, 12, 7, 0, 0, tzinfo=UTC),
    )
    product = ProductInfo(
        product_id=1699,
        symbol="ETHUSD",
        contract_value=Decimal("0.01"),
        min_trade_size=1,
        tick_size=Decimal("0.1"),
        max_leverage=Decimal("50"),
    )
    with pytest.raises(ValidationError, match="looks like percentage not fraction"):
        EligibleSignal(
            original_signal=signal,
            product=product,
            lot_notional_inr=Decimal("2550"),
            sl_amount_inr=Decimal("51"),
            reason_code=None,
            detail="eligible",
            funding_rate_8h=Decimal("0.05"),
        )
