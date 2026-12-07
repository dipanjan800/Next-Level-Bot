"""Rolling 30-day return correlation guard with 1h Redis caching and fail-soft PG audit."""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from itertools import combinations
from typing import Any

import numpy as np
import redis.asyncio as aioredis

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import (
    CORRELATION_COMBINED_RISK_MAX_PCT,
    CORRELATION_THRESHOLD,
    RISK_PER_TRADE_PCT_MAX_DECIMAL,
)
from shared.logging_config import get_logger
from shared.utils import timeframe_to_seconds
from worker.data.rest_client import DeltaRestClient
from worker.db import execute

__all__ = [
    "CORRELATION_CACHE_KEY_PREFIX",
    "CORRELATION_CACHE_TTL_SEC",
    "CORRELATION_LOOKBACK_DAYS",
    "DEFAULT_CORRELATION_SYMBOLS",
    "build_correlation_cache_key",
    "check_correlation_cap",
    "compute_correlations",
    "get_correlation",
]

CORRELATION_LOOKBACK_DAYS = 30
CORRELATION_CACHE_TTL_SEC = 3600
CORRELATION_CACHE_KEY_PREFIX = "corr:30d"
DEFAULT_CORRELATION_SYMBOLS: tuple[str, str, str] = ("BTCUSD", "ETHUSD", "PAXGUSD")

_DAILY_TIMEFRAME = "1d"
_CORR_PRECISION = 4
_RISK_PRECISION = 4
_DEFAULT_SNAPSHOT_RISK = Decimal("0.0")

_SQL_INSERT_CORRELATION_SNAPSHOT = """
INSERT INTO correlation_snapshots (
    window_days,
    btc_eth_corr,
    btc_paxg_corr,
    eth_paxg_corr,
    combined_risk_pct,
    ts_utc
)
VALUES ($1, $2, $3, $4, $5, $6)
"""

logger = get_logger(__name__)


def build_correlation_cache_key(sym_a: str, sym_b: str) -> str:
    """Build order-invariant Redis cache key 'corr:30d:{sorted_a}:{sorted_b}'."""
    pair = sorted((sym_a, sym_b))
    return f"{CORRELATION_CACHE_KEY_PREFIX}:{pair[0]}:{pair[1]}"


def _to_bounded_decimal(corr: float | None) -> Decimal | None:
    """Convert correlation float to NUMERIC(5,4)-compatible Decimal clamped to [-1, 1]."""
    if corr is None or not math.isfinite(corr):
        return None
    clamped = max(-1.0, min(1.0, corr))
    return Decimal(str(round(clamped, _CORR_PRECISION)))


async def _save_correlation_snapshot(
    correlations: dict[str, dict[str, float]],
    *,
    combined_risk_pct: Decimal = _DEFAULT_SNAPSHOT_RISK,
    window_days: int = CORRELATION_LOOKBACK_DAYS,
) -> None:
    """Persist audit row in correlation_snapshots; log WARNING without raising on DB errors."""
    btc_eth = _to_bounded_decimal(correlations.get("BTCUSD", {}).get("ETHUSD"))
    btc_paxg = _to_bounded_decimal(correlations.get("BTCUSD", {}).get("PAXGUSD"))
    eth_paxg = _to_bounded_decimal(correlations.get("ETHUSD", {}).get("PAXGUSD"))
    risk_decimal = Decimal(str(round(float(combined_risk_pct), _RISK_PRECISION)))

    try:
        await execute(
            _SQL_INSERT_CORRELATION_SNAPSHOT,
            window_days,
            btc_eth,
            btc_paxg,
            eth_paxg,
            risk_decimal,
            datetime.now(UTC),
        )
    except Exception:
        logger.warning("save_correlation_snapshot_failed", exc_info=True)


def _compute_log_returns(closes: Sequence[float]) -> list[float] | None:
    """Compute log returns ln(close[i]/close[i-1]); return None on invalid prices/zero std."""
    if len(closes) < 2:
        return None
    returns: list[float] = []
    for idx in range(1, len(closes)):
        prev_close = closes[idx - 1]
        curr_close = closes[idx]
        if prev_close <= 0 or curr_close <= 0:
            return None
        val = math.log(curr_close / prev_close)
        if not math.isfinite(val):
            return None
        returns.append(val)
    if float(np.std(returns)) == 0.0:
        return None
    return returns


async def compute_correlations(
    rest_client: DeltaRestClient,
    symbols: Sequence[str] = DEFAULT_CORRELATION_SYMBOLS,
    lookback_days: int = CORRELATION_LOOKBACK_DAYS,
    redis_client: aioredis.Redis | None = None,
) -> dict[str, dict[str, float]]:
    """Compute pairwise Pearson log-return correlations, cache 1h in Redis, and audit DB."""
    result: dict[str, dict[str, float]] = {}
    uncached_pairs: list[tuple[str, str]] = []
    for sym_a, sym_b in combinations(symbols, 2):
        key = build_correlation_cache_key(sym_a, sym_b)
        cached_val: float | None = None
        if redis_client is not None:
            try:
                raw_cached = await redis_client.get(key)
                if raw_cached is not None:
                    parsed = float(raw_cached)
                    if math.isfinite(parsed):
                        cached_val = parsed
            except Exception as exc:
                logger.debug(
                    "correlation_cache_read_failed",
                    key=key,
                    error_type=type(exc).__name__,
                )
        if cached_val is not None:
            result.setdefault(sym_a, {})[sym_b] = cached_val
            result.setdefault(sym_b, {})[sym_a] = cached_val
        else:
            uncached_pairs.append((sym_a, sym_b))

    if not uncached_pairs:
        return result

    needed_symbols = {sym for pair in uncached_pairs for sym in pair}
    day_sec = timeframe_to_seconds(_DAILY_TIMEFRAME)
    now_ts = int(time.time())
    start_ts = now_ts - (lookback_days + 1) * day_sec

    fetched: dict[str, list[float]] = {}
    for symbol in symbols:
        if symbol not in needed_symbols:
            continue
        candles = await rest_client.fetch_candles(
            symbol=symbol,
            timeframe=_DAILY_TIMEFRAME,
            start_ts=start_ts,
            end_ts=now_ts,
        )
        if len(candles) < lookback_days + 1:
            logger.warning(
                "correlation_insufficient_data",
                symbol=symbol,
                candles_count=len(candles),
                required=lookback_days + 1,
            )
            continue

        closes = [float(candle.close) for candle in candles[-(lookback_days + 1) :]]
        returns = _compute_log_returns(closes)
        if returns is None or len(returns) < lookback_days:
            logger.warning("correlation_zero_variance_or_invalid", symbol=symbol)
            continue
        fetched[symbol] = returns

    for sym_a, sym_b in uncached_pairs:
        if sym_a not in fetched or sym_b not in fetched:
            continue
        corr = float(np.corrcoef(fetched[sym_a], fetched[sym_b])[0, 1])
        if not math.isfinite(corr):
            continue
        key = build_correlation_cache_key(sym_a, sym_b)
        if redis_client is not None:
            try:
                await redis_client.setex(key, CORRELATION_CACHE_TTL_SEC, str(corr))
            except Exception as exc:
                logger.warning(
                    "correlation_cache_write_failed",
                    key=key,
                    error_type=type(exc).__name__,
                )
        result.setdefault(sym_a, {})[sym_b] = corr
        result.setdefault(sym_b, {})[sym_a] = corr

    await _save_correlation_snapshot(result, window_days=lookback_days)
    return result


async def get_correlation(
    rest_client: DeltaRestClient,
    sym_a: str,
    sym_b: str,
    redis_client: aioredis.Redis | None = None,
) -> float | None:
    """Read order-invariant 30d correlation from Redis cache first; compute on miss."""
    if sym_a == sym_b:
        return 1.0

    key = build_correlation_cache_key(sym_a, sym_b)
    if redis_client is not None:
        try:
            cached = await redis_client.get(key)
            if cached is not None:
                parsed = float(cached)
                if math.isfinite(parsed):
                    return parsed
        except Exception as exc:
            logger.debug(
                "correlation_cache_read_failed",
                key=key,
                error_type=type(exc).__name__,
            )

    correlations = await compute_correlations(
        rest_client,
        symbols=(sym_a, sym_b),
        redis_client=redis_client,
    )
    return correlations.get(sym_a, {}).get(sym_b)


def check_correlation_cap(
    symbol: str,
    current_positions: Sequence[dict[str, Any]],
    correlations: dict[str, dict[str, float]],
    new_signal_risk: Decimal = RISK_PER_TRADE_PCT_MAX_DECIMAL,
) -> tuple[ReasonCode | None, Decimal, str]:
    """Enforce strict corr > 0.7 and combined Decimal risk > 0.03 cap (fail-closed)."""
    combined: Decimal = new_signal_risk
    if not current_positions:
        return (None, combined, "no open positions")

    correlated_symbols: list[str] = []
    for pos in current_positions:
        pos_sym = str(pos["symbol"])
        corr: float | None = 1.0 if pos_sym == symbol else correlations.get(symbol, {}).get(pos_sym)
        if corr is None:
            # Fail-closed when correlation data is missing while positions are open.
            corr = 1.0
        if float(corr) > CORRELATION_THRESHOLD:
            combined += RISK_PER_TRADE_PCT_MAX_DECIMAL
            correlated_symbols.append(pos_sym)

    if combined > CORRELATION_COMBINED_RISK_MAX_PCT:
        detail = (
            f"combined={combined} exceeds cap {CORRELATION_COMBINED_RISK_MAX_PCT}; "
            f"correlated_with={correlated_symbols}"
        )
        return (ReasonCode.CORRELATION_CAP_EXCEEDED, combined, detail)

    return (None, combined, f"within cap (correlated={len(correlated_symbols)})")
