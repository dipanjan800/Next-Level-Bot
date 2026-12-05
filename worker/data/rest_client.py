"""Async Delta Exchange India REST client for historical candle backfill.

Uses httpx.AsyncClient with an explicit 30-second timeout per docs/RULES.md
Section 4, handles HTTP 429 rate-limit backoff for read-only GET requests,
and returns ascending UTC Candle models.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime

import httpx

from shared.logging_config import get_logger
from shared.redis_client import DeltaRateLimiter
from shared.schemas.candle import Candle

__all__ = [
    "DELTA_ENV_VAR",
    "DELTA_REST_DEMO_URL",
    "DELTA_REST_LIVE_URL",
    "DELTA_REST_TIMEOUT_SEC",
    "HTTP_TOO_MANY_REQUESTS",
    "MAX_RATE_LIMIT_RETRIES",
    "RETRY_BACKOFF_MULTIPLIER",
    "RETRY_BASE_DELAY_SEC",
    "DeltaRestClient",
    "RateLimitExceeded",
    "resolve_rest_url",
    "timeframe_to_seconds",
]

DELTA_ENV_VAR = "DELTA_ENV"
DELTA_REST_DEMO_URL = "https://cdn-ind.testnet.deltaex.org"
DELTA_REST_LIVE_URL = "https://api.india.delta.exchange"

DELTA_REST_TIMEOUT_SEC = 30.0
MAX_RATE_LIMIT_RETRIES = 3
RETRY_BASE_DELAY_SEC = 1.0
RETRY_BACKOFF_MULTIPLIER = 2.0
HTTP_TOO_MANY_REQUESTS = 429

_CANDLES_PATH = "/v2/history/candles"
_TIMEFRAME_UNIT_SECONDS: dict[str, int] = {
    "m": 60,
    "h": 3600,
    "d": 86400,
}

logger = get_logger(__name__)


def resolve_rest_url(delta_env: str | None = None) -> str:
    """Resolve Delta India REST API base URL from explicit arg or DELTA_ENV."""
    env_value = (
        delta_env if delta_env is not None else os.environ.get(DELTA_ENV_VAR, "demo")
    ).strip()
    if env_value.lower() == "live":
        return DELTA_REST_LIVE_URL
    return DELTA_REST_DEMO_URL


def timeframe_to_seconds(timeframe: str) -> int:
    """Convert a candlestick timeframe string (e.g., 1m, 15m, 1h) to seconds."""
    if len(timeframe) < 2:
        raise ValueError(f"invalid timeframe: {timeframe!r}")
    unit = timeframe[-1]
    multiplier = _TIMEFRAME_UNIT_SECONDS.get(unit)
    if multiplier is None:
        raise ValueError(f"unsupported timeframe unit: {timeframe!r}")
    count = int(timeframe[:-1])
    if count <= 0:
        raise ValueError(f"timeframe multiplier must be positive: {timeframe!r}")
    return count * multiplier


def _compute_retry_delay(response: httpx.Response, attempt: int) -> float:
    """Resolve retry delay from numeric Retry-After header or exponential backoff."""
    retry_after = response.headers.get("Retry-After", "").strip()
    if retry_after:
        try:
            parsed = float(retry_after)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return RETRY_BASE_DELAY_SEC * (RETRY_BACKOFF_MULTIPLIER**attempt)


class RateLimitExceeded(RuntimeError):
    """Raised fail-closed when Redis rate limits block an outbound Delta REST call."""


class DeltaRestClient:
    """Async HTTP client fetching historical OHLCV candles from Delta India."""

    def __init__(
        self,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
        rate_limiter: DeltaRateLimiter | None = None,
    ) -> None:
        """Initialize base URL, httpx.AsyncClient (30s timeout), and optional limiter."""
        resolved = base_url if base_url is not None else resolve_rest_url()
        self.base_url = resolved.rstrip("/")
        self._owns_client = client is None
        self._client = (
            client if client is not None else httpx.AsyncClient(timeout=DELTA_REST_TIMEOUT_SEC)
        )
        self.rate_limiter = rate_limiter

    async def close(self) -> None:
        """Close the underlying httpx.AsyncClient if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()

    async def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        start_ts: int,
        end_ts: int,
    ) -> list[Candle]:
        """Fetch historical candles for [start_ts, end_ts] sorted oldest-first."""
        url = f"{self.base_url}{_CANDLES_PATH}"
        params: dict[str, str | int] = {
            "resolution": timeframe,
            "symbol": symbol,
            "start": start_ts,
            "end": end_ts,
        }
        headers = {"Accept": "application/json"}

        response: httpx.Response | None = None
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            if self.rate_limiter is not None and not await self.rate_limiter.acquire(
                weight=1,
                scope=symbol,
            ):
                logger.warning(
                    "rest_rate_limit_exceeded",
                    symbol=symbol,
                    timeframe=timeframe,
                )
                raise RateLimitExceeded("Delta rate limit exceeded")
            response = await self._client.get(url, params=params, headers=headers)
            if response.status_code == HTTP_TOO_MANY_REQUESTS:
                if attempt >= MAX_RATE_LIMIT_RETRIES:
                    response.raise_for_status()
                delay = _compute_retry_delay(response, attempt)
                logger.warning(
                    "rest_rate_limited",
                    symbol=symbol,
                    timeframe=timeframe,
                    attempt=attempt + 1,
                    retry_after_sec=delay,
                )
                await asyncio.sleep(delay)
                continue
            response.raise_for_status()
            break

        if response is None:
            return []

        payload = response.json()
        if not isinstance(payload, dict) or payload.get("success") is False:
            raise ValueError(f"Delta REST error for {symbol} {timeframe}")

        raw_rows = payload.get("result")
        if not isinstance(raw_rows, list):
            return []

        candles: list[Candle] = []
        for item in raw_rows:
            if not isinstance(item, dict):
                continue
            ts_utc = datetime.fromtimestamp(int(item["time"]), tz=UTC)
            candles.append(
                Candle.model_validate(
                    {
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "ts_utc": ts_utc,
                        "open": item["open"],
                        "high": item["high"],
                        "low": item["low"],
                        "close": item["close"],
                        "volume": item["volume"],
                    }
                )
            )

        candles.sort(key=lambda candle: candle.ts_utc)
        return candles
