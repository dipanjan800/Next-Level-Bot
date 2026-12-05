"""Mocked unit tests for shared.redis_client and DeltaRestClient rate limiting."""

from __future__ import annotations

import io
import json
import re
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from redis.exceptions import RedisError

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.redis_client import LIMIT_1S_OPS, LIMIT_5M_WEIGHT, DeltaRateLimiter
from worker.data.delta_ws import DeltaWebSocketClient
from worker.data.rest_client import DeltaRestClient, RateLimitExceeded


class _FakeLuaRedis:
    """In-memory async Redis mock evaluating the sorted-set rate-limit Lua logic."""

    def __init__(self) -> None:
        self.sets: dict[str, list[tuple[float, str]]] = {}

    async def eval(
        self,
        _script: str,
        _numkeys: int,
        key_1s: str,
        key_5m: str,
        now: float,
        win_1s: int,
        lim_1s: int,
        win_5m: int,
        lim_5m: int,
        weight: int,
        req_id: str,
    ) -> int:
        def _prune_and_sum(key: str, window: int) -> int:
            kept = [entry for entry in self.sets.get(key, []) if entry[0] > now - window]
            self.sets[key] = kept
            total = 0
            for _score, member in kept:
                match = re.search(r":([0-9]+)$", member)
                if match:
                    total += int(match.group(1))
            return total

        if _prune_and_sum(key_1s, win_1s) + weight > lim_1s:
            return 0
        if _prune_and_sum(key_5m, win_5m) + weight > lim_5m:
            return 0

        member = f"{req_id}:{weight}"
        self.sets.setdefault(key_1s, []).append((now, member))
        self.sets.setdefault(key_5m, []).append((now, member))
        return 1


async def test_rate_limiter_acquires_under_limit() -> None:
    """Requests within 1s and 5m quotas succeed and record weight."""
    fake_redis = _FakeLuaRedis()
    limiter = DeltaRateLimiter(fake_redis)  # type: ignore[arg-type]

    allowed = await limiter.acquire(weight=5, scope="BTCUSD")

    assert allowed is True
    assert len(fake_redis.sets["delta:rl:1s:BTCUSD"]) == 1
    assert len(fake_redis.sets["delta:rl:5m"]) == 1


async def test_rate_limiter_blocks_over_500_per_sec() -> None:
    """Exceeding 500 ops within 1 second returns False immediately."""
    fake_redis = _FakeLuaRedis()
    limiter = DeltaRateLimiter(fake_redis)  # type: ignore[arg-type]

    with patch("shared.redis_client.time.time", return_value=1_700_000_000.0):
        assert await limiter.acquire(weight=LIMIT_1S_OPS, scope="ETHUSD") is True
        assert await limiter.acquire(weight=1, scope="ETHUSD") is False


async def test_rate_limiter_blocks_over_20000_per_5min() -> None:
    """Exceeding 20,000 weight across 5 minutes returns False even across 1s resets."""
    fake_redis = _FakeLuaRedis()
    limiter = DeltaRateLimiter(fake_redis)  # type: ignore[arg-type]

    with patch("shared.redis_client.time.time", return_value=1_700_000_000.0):
        assert await limiter.acquire(weight=LIMIT_1S_OPS, scope="BTCUSD") is True
        assert await limiter.acquire(weight=LIMIT_1S_OPS, scope="ETHUSD") is True

    fake_redis.sets["delta:rl:5m"] = [(1_700_000_000.0, "seed:20000")]
    with patch("shared.redis_client.time.time", return_value=1_700_000_005.0):
        assert await limiter.acquire(weight=1, scope="PAXGUSD") is False
        assert LIMIT_5M_WEIGHT == 20_000


async def test_rate_limiter_fails_closed_on_redis_error() -> None:
    """RedisError logs REDIS_UNAVAILABLE and returns False without crashing."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_redis = MagicMock()
    mock_redis.eval = AsyncMock(side_effect=RedisError("connection refused"))
    limiter = DeltaRateLimiter(mock_redis)

    allowed = await limiter.acquire(weight=1, scope="BTCUSD")

    assert allowed is False
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    err_logs = [entry for entry in logs if entry.get("event") == "redis_rate_limiter_unavailable"]
    assert len(err_logs) == 1
    assert err_logs[0]["reason_code"] == ReasonCode.REDIS_UNAVAILABLE


async def test_rest_client_calls_rate_limiter_before_http() -> None:
    """DeltaRestClient acquires quota from rate_limiter before sending HTTP GET."""
    call_order: list[str] = []
    mock_limiter = MagicMock(spec=DeltaRateLimiter)

    async def _acquire(*_args: object, **_kwargs: object) -> bool:
        call_order.append("acquire")
        return True

    mock_limiter.acquire = AsyncMock(side_effect=_acquire)

    def _handler(_request: httpx.Request) -> httpx.Response:
        call_order.append("http_get")
        return httpx.Response(200, json={"success": True, "result": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        rest = DeltaRestClient(client=http_client, rate_limiter=mock_limiter)
        candles = await rest.fetch_candles("BTCUSD", "1m", 100, 200)

    assert candles == []
    assert call_order == ["acquire", "http_get"]
    mock_limiter.acquire.assert_awaited_once_with(weight=1, scope="BTCUSD")


async def test_rest_client_handles_rate_limit_exceeded() -> None:
    """Denied acquire raises RateLimitExceeded without HTTP call; WS backfill logs cleanly."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    http_called = False
    mock_limiter = MagicMock(spec=DeltaRateLimiter)
    mock_limiter.acquire = AsyncMock(return_value=False)

    def _handler(_request: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200, json={"success": True, "result": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        rest = DeltaRestClient(client=http_client, rate_limiter=mock_limiter)
        with pytest.raises(RateLimitExceeded):
            await rest.fetch_candles("ETHUSD", "1m", 100, 200)

        assert http_called is False

        ws = DeltaWebSocketClient(symbols=("ETHUSD",), timeframes=("1m",), rest_client=rest)
        ws.last_ts[("ETHUSD", "1m")] = 1_000_000
        with patch("worker.data.delta_ws.time.time", return_value=1_000_060.0):
            await ws._backfill_missed_candles("ETHUSD", "1m")

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    warn_logs = [entry for entry in logs if entry.get("event") == "ws_backfill_failed"]
    assert len(warn_logs) == 1
    assert warn_logs[0]["level"] == "warning"
    assert warn_logs[0]["reason"] == "RATE_LIMITED"
