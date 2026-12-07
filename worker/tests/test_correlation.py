"""Unit tests for Task 8.1b-ii rolling 30d correlation calculation, caching, and cap guard."""

from __future__ import annotations

import io
import json
import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.candle import Candle
from worker.data.rest_client import DeltaRestClient
from worker.risk.correlation import (
    CORRELATION_CACHE_TTL_SEC,
    check_correlation_cap,
    compute_correlations,
    get_correlation,
)


def _daily_candles_from_returns(symbol: str, returns: list[float]) -> list[Candle]:
    """Build 31 daily candles from 30 log returns so ln(close[t]/close[t-1]) == returns."""
    start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    price = 100.0
    candles = [
        Candle(
            symbol=symbol,
            timeframe="1d",
            ts_utc=start,
            open=price,
            high=price * 1.01,
            low=price * 0.99,
            close=price,
            volume=1000.0,
        )
    ]
    for idx, r in enumerate(returns, start=1):
        price = price * math.exp(r)
        candles.append(
            Candle(
                symbol=symbol,
                timeframe="1d",
                ts_utc=start + timedelta(days=idx),
                open=price,
                high=price * 1.01,
                low=price * 0.99,
                close=price,
                volume=1000.0,
            )
        )
    return candles


async def test_compute_perfect_positive_correlation() -> None:
    """Identical 30-day log-return series yields correlation == 1.0 symmetrically."""
    returns = [0.01 if idx % 2 == 0 else -0.005 for idx in range(30)]
    btc_bars = _daily_candles_from_returns("BTCUSD", returns)
    eth_bars = _daily_candles_from_returns("ETHUSD", returns)

    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock(side_effect=[btc_bars, eth_bars])

    with patch("worker.risk.correlation.execute", new=AsyncMock(return_value="INSERT 0 1")):
        corr_map = await compute_correlations(mock_rest, symbols=("BTCUSD", "ETHUSD"))

    assert math.isclose(corr_map["BTCUSD"]["ETHUSD"], 1.0, abs_tol=1e-9)
    assert math.isclose(corr_map["ETHUSD"]["BTCUSD"], 1.0, abs_tol=1e-9)


async def test_compute_perfect_negative_correlation() -> None:
    """Exact negated return series yields correlation == -1.0."""
    returns_a = [0.01 if idx % 2 == 0 else -0.005 for idx in range(30)]
    returns_b = [-val for val in returns_a]
    btc_bars = _daily_candles_from_returns("BTCUSD", returns_a)
    paxg_bars = _daily_candles_from_returns("PAXGUSD", returns_b)

    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock(side_effect=[btc_bars, paxg_bars])

    with patch("worker.risk.correlation.execute", new=AsyncMock(return_value="INSERT 0 1")):
        corr_map = await compute_correlations(mock_rest, symbols=("BTCUSD", "PAXGUSD"))

    assert math.isclose(corr_map["BTCUSD"]["PAXGUSD"], -1.0, abs_tol=1e-9)


async def test_compute_uncorrelated_returns_near_zero() -> None:
    """Orthogonal symmetric +/- return series yields correlation near 0.0."""
    # Alternating blocks orthogonal over 30 points: (+a, -a) vs (+b, +b, -b, -b, ...)
    base = [0.01 if idx % 2 == 0 else -0.01 for idx in range(28)] + [0.01, -0.01]
    ortho = [0.01 if (idx // 2) % 2 == 0 else -0.01 for idx in range(28)] + [0.0, 0.0]
    btc_bars = _daily_candles_from_returns("BTCUSD", base)
    paxg_bars = _daily_candles_from_returns("PAXGUSD", ortho)

    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock(side_effect=[btc_bars, paxg_bars])

    with patch("worker.risk.correlation.execute", new=AsyncMock(return_value="INSERT 0 1")):
        corr_map = await compute_correlations(mock_rest, symbols=("BTCUSD", "PAXGUSD"))

    assert abs(corr_map["BTCUSD"]["PAXGUSD"]) < 0.1


async def test_compute_zero_variance_returns_none() -> None:
    """Flat closes (zero variance returns) fail closed and omit pair cleanly."""
    flat_returns = [0.0] * 30
    varied_returns = [0.01 if idx % 2 == 0 else -0.01 for idx in range(30)]
    flat_bars = _daily_candles_from_returns("PAXGUSD", flat_returns)
    btc_bars = _daily_candles_from_returns("BTCUSD", varied_returns)

    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock(side_effect=[btc_bars, flat_bars])

    with patch("worker.risk.correlation.execute", new=AsyncMock(return_value="INSERT 0 1")):
        corr = await get_correlation(mock_rest, "BTCUSD", "PAXGUSD")

    assert corr is None


async def test_compute_insufficient_data_returns_none() -> None:
    """Fewer than 31 daily candles (< 30 returns) fails closed returning None."""
    short_bars = _daily_candles_from_returns("BTCUSD", [0.01] * 10)
    full_bars = _daily_candles_from_returns("ETHUSD", [0.01] * 30)

    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock(side_effect=[short_bars, full_bars])

    with patch("worker.risk.correlation.execute", new=AsyncMock(return_value="INSERT 0 1")):
        corr = await get_correlation(mock_rest, "BTCUSD", "ETHUSD")

    assert corr is None


async def test_compute_caches_in_redis_1h_ttl() -> None:
    """Computed pair correlation is cached in Redis with 3600s TTL and sorted key."""
    returns = [0.01 if idx % 2 == 0 else -0.005 for idx in range(30)]
    btc_bars = _daily_candles_from_returns("BTCUSD", returns)
    eth_bars = _daily_candles_from_returns("ETHUSD", returns)

    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock(side_effect=[btc_bars, eth_bars])
    mock_redis = MagicMock()
    mock_redis.get = AsyncMock(return_value=None)
    mock_redis.setex = AsyncMock(return_value=True)

    with patch("worker.risk.correlation.execute", new=AsyncMock(return_value="INSERT 0 1")):
        await compute_correlations(
            mock_rest,
            symbols=("ETHUSD", "BTCUSD"),
            redis_client=mock_redis,
        )

    mock_redis.setex.assert_awaited_once()
    key, ttl, _val = mock_redis.setex.call_args.args
    assert key == "corr:30d:BTCUSD:ETHUSD"
    assert ttl == CORRELATION_CACHE_TTL_SEC


async def test_get_correlation_reads_cache_first() -> None:
    """Warm order-invariant Redis cache returns correlation without REST calls."""
    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock()
    mock_redis = MagicMock()
    mock_redis.get = AsyncMock(return_value="0.82")

    corr = await get_correlation(mock_rest, "ETHUSD", "BTCUSD", redis_client=mock_redis)

    assert corr == 0.82
    mock_redis.get.assert_awaited_once_with("corr:30d:BTCUSD:ETHUSD")
    mock_rest.fetch_candles.assert_not_awaited()


async def test_get_correlation_computes_on_miss() -> None:
    """Redis cache miss triggers REST candle computation and populates cache."""
    returns = [0.01 if idx % 2 == 0 else -0.005 for idx in range(30)]
    btc_bars = _daily_candles_from_returns("BTCUSD", returns)
    eth_bars = _daily_candles_from_returns("ETHUSD", returns)

    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock(side_effect=[btc_bars, eth_bars])
    mock_redis = MagicMock()
    mock_redis.get = AsyncMock(return_value=None)
    mock_redis.setex = AsyncMock(return_value=True)

    with patch("worker.risk.correlation.execute", new=AsyncMock(return_value="INSERT 0 1")):
        corr = await get_correlation(mock_rest, "BTCUSD", "ETHUSD", redis_client=mock_redis)

    assert corr is not None
    assert math.isclose(corr, 1.0, abs_tol=1e-9)
    mock_redis.setex.assert_awaited_once()


def test_check_cap_no_positions_always_passes() -> None:
    """Zero open positions always passes even with empty correlation matrix."""
    reason, combined, detail = check_correlation_cap("ETHUSD", [], {})
    assert reason is None
    assert combined == Decimal("0.02")
    assert "no open positions" in detail


def test_check_cap_with_correlated_position_blocks() -> None:
    """Open correlated position (0.85 > 0.7) pushes risk 0.04 > 0.03 and blocks."""
    reason, combined, detail = check_correlation_cap(
        "ETHUSD",
        [{"symbol": "BTCUSD", "mode": "swing"}],
        {"ETHUSD": {"BTCUSD": 0.85}},
    )
    assert reason == ReasonCode.CORRELATION_CAP_EXCEEDED
    assert combined == Decimal("0.04")
    assert "BTCUSD" in detail


def test_check_cap_with_uncorrelated_position_passes() -> None:
    """Uncorrelated open position (0.3 <= 0.7) keeps risk at 0.02 and passes."""
    reason, combined, _ = check_correlation_cap(
        "PAXGUSD",
        [{"symbol": "BTCUSD", "mode": "swing"}],
        {"PAXGUSD": {"BTCUSD": 0.3}},
    )
    assert reason is None
    assert combined == Decimal("0.02")


def test_check_cap_missing_corr_fails_closed_uses_1_0() -> None:
    """Missing correlation data with an open position fails closed as corr=1.0 and blocks."""
    reason, combined, _ = check_correlation_cap(
        "ETHUSD",
        [{"symbol": "BTCUSD", "mode": "swing"}],
        {},
    )
    assert reason == ReasonCode.CORRELATION_CAP_EXCEEDED
    assert combined == Decimal("0.04")


def test_check_cap_corr_exactly_0_7_not_blocked() -> None:
    """Strict > 0.7 boundary: corr == 0.7 does NOT count as correlated."""
    reason, combined, _ = check_correlation_cap(
        "ETHUSD",
        [{"symbol": "BTCUSD", "mode": "swing"}],
        {"ETHUSD": {"BTCUSD": 0.7}},
    )
    assert reason is None
    assert combined == Decimal("0.02")


def test_check_cap_combined_exactly_0_03_not_blocked() -> None:
    """Strict > 0.03 boundary: combined == Decimal('0.03') passes cleanly."""
    reason, combined, _ = check_correlation_cap(
        "ETHUSD",
        [{"symbol": "BTCUSD", "mode": "swing"}],
        {"ETHUSD": {"BTCUSD": 0.9}},
        new_signal_risk=Decimal("0.01"),
    )
    assert reason is None
    assert combined == Decimal("0.03")


def test_check_cap_decimal_precision() -> None:
    """Decimal aggregation avoids binary float drift (0.02 + 0.02 + 0.02 == Decimal('0.06'))."""
    reason, combined, _ = check_correlation_cap(
        "ETHUSD",
        [
            {"symbol": "BTCUSD", "mode": "swing"},
            {"symbol": "PAXGUSD", "mode": "swing"},
        ],
        {"ETHUSD": {"BTCUSD": 0.9, "PAXGUSD": 0.8}},
    )
    assert reason == ReasonCode.CORRELATION_CAP_EXCEEDED
    assert combined == Decimal("0.06")


async def test_snapshot_db_write_fail_soft() -> None:
    """correlation_snapshots DB error logs WARNING and returns computed map cleanly."""
    returns = [0.01 if idx % 2 == 0 else -0.005 for idx in range(30)]
    btc_bars = _daily_candles_from_returns("BTCUSD", returns)
    eth_bars = _daily_candles_from_returns("ETHUSD", returns)

    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock(side_effect=[btc_bars, eth_bars])
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)

    with patch(
        "worker.risk.correlation.execute",
        new=AsyncMock(side_effect=RuntimeError("db_down")),
    ):
        corr_map = await compute_correlations(mock_rest, symbols=("BTCUSD", "ETHUSD"))

    assert math.isclose(corr_map["BTCUSD"]["ETHUSD"], 1.0, abs_tol=1e-9)
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(
        entry.get("event") == "save_correlation_snapshot_failed" and entry.get("level") == "warning"
        for entry in logs
    )
