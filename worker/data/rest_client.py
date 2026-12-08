"""Async Delta Exchange India REST client for historical candle backfill.

Uses httpx.AsyncClient with an explicit 30-second timeout per docs/RULES.md
Section 4, handles HTTP 429 rate-limit backoff for read-only GET requests,
and returns ascending UTC Candle models.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from shared.constants.risk_limits import FUNDING_RATE_SANITY_MAX
from shared.logging_config import get_logger
from shared.redis_client import DeltaRateLimiter
from shared.schemas.candle import Candle
from shared.utils import timeframe_to_seconds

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
    "get_default_rest_client",
    "resolve_rest_url",
    "set_default_rest_client",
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
_PRODUCTS_PATH = "/v2/products"
_TICKERS_PATH_PREFIX = "/v2/tickers"
_PRODUCTS_SCOPE = "products"
_PERCENT_TO_FRACTION_DIVISOR = Decimal("100")

_default_client: DeltaRestClient | None = None

logger = get_logger(__name__)


def set_default_rest_client(client: DeltaRestClient | None) -> None:
    """Register or clear process-wide DeltaRestClient instance for pipeline cycles."""
    global _default_client
    _default_client = client


def get_default_rest_client() -> DeltaRestClient | None:
    """Return process-wide DeltaRestClient instance if initialized."""
    return _default_client


def resolve_rest_url(delta_env: str | None = None) -> str:
    """Resolve Delta India REST API base URL from explicit arg or DELTA_ENV."""
    env_value = (
        delta_env if delta_env is not None else os.environ.get(DELTA_ENV_VAR, "demo")
    ).strip()
    if env_value.lower() == "live":
        return DELTA_REST_LIVE_URL
    return DELTA_REST_DEMO_URL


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

    async def _get_json(
        self,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        scope: str = _PRODUCTS_SCOPE,
        timeframe: str | None = None,
    ) -> dict[str, Any] | None:
        """Issue rate-limited GET request with 429 retry and payload validation."""
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        response: httpx.Response | None = None

        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            if self.rate_limiter is not None and not await self.rate_limiter.acquire(
                weight=1,
                scope=scope,
            ):
                logger.warning(
                    "rest_rate_limit_exceeded",
                    symbol=scope,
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
                    symbol=scope,
                    timeframe=timeframe,
                    attempt=attempt + 1,
                    retry_after_sec=delay,
                )
                await asyncio.sleep(delay)
                continue
            response.raise_for_status()
            break

        if response is None:
            return None

        payload = response.json()
        if not isinstance(payload, dict) or payload.get("success") is False:
            raise ValueError(f"Delta REST error for {path} scope={scope}")
        return payload

    async def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        start_ts: int,
        end_ts: int,
    ) -> list[Candle]:
        """Fetch historical candles for [start_ts, end_ts] sorted oldest-first."""
        params: dict[str, str | int] = {
            "resolution": timeframe,
            "symbol": symbol,
            "start": start_ts,
            "end": end_ts,
        }
        payload = await self._get_json(
            _CANDLES_PATH,
            params=params,
            scope=symbol,
            timeframe=timeframe,
        )
        if payload is None:
            return []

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

    async def fetch_products(self) -> list[dict[str, Any]]:
        """Fetch /v2/products contract specs (preserves id, contract_value, tick_size)."""
        payload = await self._get_json(_PRODUCTS_PATH, scope=_PRODUCTS_SCOPE)
        if payload is None:
            return []

        raw_rows = payload.get("result")
        if not isinstance(raw_rows, list):
            return []
        products: list[dict[str, Any]] = []
        for item in raw_rows:
            if not isinstance(item, dict):
                continue
            if item.get("id") is not None and "product_id" not in item:
                item = {**item, "product_id": int(item["id"])}
            products.append(item)
        return products

    async def fetch_funding_rate(self, symbol: str) -> Decimal:
        """Fetch current 8h perpetual funding rate as a decimal fraction.

        Delta returns funding_rate in percentage points; this method returns decimal fraction.
        """
        payload = await self._get_json(f"{_TICKERS_PATH_PREFIX}/{symbol}", scope=symbol)
        if payload is None:
            raise ValueError(f"Empty ticker response for {symbol}")

        result = payload.get("result")
        if not isinstance(result, dict):
            raise ValueError(f"funding_rate missing for {symbol}")

        raw = result.get("funding_rate")
        if raw is None:
            raise ValueError(f"funding_rate missing for {symbol}")

        try:
            rate = Decimal(str(raw)) / _PERCENT_TO_FRACTION_DIVISOR
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Invalid funding_rate={raw!r} for {symbol}") from exc

        if not rate.is_finite() or abs(rate) > FUNDING_RATE_SANITY_MAX:
            raise ValueError(f"Sanity check failed: rate={rate} exceeds 1%, likely units bug")

        return rate
