"""Startup REST candle warmup populating CandleBuffer before scheduler starts."""

from __future__ import annotations

import time
from collections.abc import Sequence

import httpx

from shared.logging_config import get_logger
from shared.utils import timeframe_to_seconds
from worker.data.candle_buffer import CandleBuffer
from worker.data.delta_ws import DEFAULT_SYMBOLS, DEFAULT_TIMEFRAMES
from worker.data.rest_client import DeltaRestClient, RateLimitExceeded
from worker.gates.indicators import MIN_CANDLES_FOR_REGIME

__all__ = [
    "DEFAULT_WARMUP_CANDLES",
    "WARMUP_LOOKBACK_MULTIPLIER",
    "warmup_buffer",
]

DEFAULT_WARMUP_CANDLES = 250
WARMUP_LOOKBACK_MULTIPLIER = 1

logger = get_logger(__name__)


async def warmup_buffer(
    rest_client: DeltaRestClient,
    buffer: CandleBuffer,
    symbols: Sequence[str] = DEFAULT_SYMBOLS,
    timeframes: Sequence[str] = DEFAULT_TIMEFRAMES,
    min_candles: int = DEFAULT_WARMUP_CANDLES,
) -> dict[tuple[str, str], int]:
    """Hydrate CandleBuffer sequentially across all streams, continuing on failures."""
    _ = MIN_CANDLES_FOR_REGIME  # minimum bars required once regime EMA200 runs
    counts: dict[tuple[str, str], int] = {}
    for symbol in symbols:
        for timeframe in timeframes:
            now_ts = int(time.time())
            tf_sec = timeframe_to_seconds(timeframe)
            start_ts = now_ts - WARMUP_LOOKBACK_MULTIPLIER * min_candles * tf_sec
            try:
                candles = await rest_client.fetch_candles(
                    symbol=symbol,
                    timeframe=timeframe,
                    start_ts=start_ts,
                    end_ts=now_ts,
                )
                buffer.add_candles(candles)
                counts[(symbol, timeframe)] = len(candles)
                logger.info(
                    "warmup_stream_loaded",
                    symbol=symbol,
                    timeframe=timeframe,
                    candles_count=len(candles),
                    warmup_fetched_target=min_candles,
                )
            except (RateLimitExceeded, httpx.HTTPError, ValueError) as exc:
                counts[(symbol, timeframe)] = 0
                logger.warning(
                    "warmup_stream_failed",
                    symbol=symbol,
                    timeframe=timeframe,
                    error_type=type(exc).__name__,
                )
    return counts
