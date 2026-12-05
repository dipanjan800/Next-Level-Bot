"""Async Redis connection pool and atomic weighted sliding-window rate limiter.

Enforces Delta Exchange India REST API limits (500 ops / 1s and 20,000 weight / 5m)
via an atomic multi-key Lua script with 5-second timeouts per docs/RULES.md Section 4.
Fails closed on Redis errors using ReasonCode.REDIS_UNAVAILABLE.
"""

from __future__ import annotations

import os
import time
import uuid
from typing import cast

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger

__all__ = [
    "LIMIT_1S_OPS",
    "LIMIT_5M_WEIGHT",
    "REDIS_KEY_1S_PREFIX",
    "REDIS_KEY_5M",
    "REDIS_TIMEOUT_SEC",
    "REDIS_URL_ENV_VAR",
    "WINDOW_1S_SEC",
    "WINDOW_5M_SEC",
    "DeltaRateLimiter",
    "close_redis",
    "get_redis",
    "init_redis",
]

REDIS_URL_ENV_VAR = "REDIS_URL"
REDIS_TIMEOUT_SEC = 5.0
_PLACEHOLDER_URL = "REPLACE_ME"

WINDOW_1S_SEC = 1
LIMIT_1S_OPS = 500
WINDOW_5M_SEC = 300
LIMIT_5M_WEIGHT = 20_000

REDIS_KEY_1S_PREFIX = "delta:rl:1s"
REDIS_KEY_5M = "delta:rl:5m"

_RATE_LIMIT_LUA = """
local key_1s = KEYS[1]
local key_5m = KEYS[2]
local now = tonumber(ARGV[1])
local win_1s = tonumber(ARGV[2])
local lim_1s = tonumber(ARGV[3])
local win_5m = tonumber(ARGV[4])
local lim_5m = tonumber(ARGV[5])
local weight = tonumber(ARGV[6])
local req_id = ARGV[7]

redis.call('ZREMRANGEBYSCORE', key_1s, '-inf', now - win_1s)
redis.call('ZREMRANGEBYSCORE', key_5m, '-inf', now - win_5m)

local function sum_weights(key)
    local total = 0
    local items = redis.call('ZRANGE', key, 0, -1)
    for i = 1, #items do
        local w = string.match(items[i], ':([0-9]+)$')
        if w then
            total = total + tonumber(w)
        end
    end
    return total
end

if sum_weights(key_1s) + weight > lim_1s then
    return 0
end
if sum_weights(key_5m) + weight > lim_5m then
    return 0
end

local member = req_id .. ':' .. tostring(weight)
redis.call('ZADD', key_1s, now, member)
redis.call('EXPIRE', key_1s, win_1s)
redis.call('ZADD', key_5m, now, member)
redis.call('EXPIRE', key_5m, win_5m)
return 1
"""

logger = get_logger(__name__)

_redis_client: aioredis.Redis | None = None


async def init_redis(url: str | None = None) -> None:
    """Initialize the global async Redis client from REDIS_URL with 5s timeout."""
    global _redis_client
    if _redis_client is not None:
        return

    raw_url = url if url is not None else os.environ.get(REDIS_URL_ENV_VAR, "")
    resolved_url = raw_url.strip()
    if not resolved_url or resolved_url == _PLACEHOLDER_URL:
        raise RuntimeError(f"{ReasonCode.MISSING_ENV}: {REDIS_URL_ENV_VAR}")

    try:
        _redis_client = aioredis.from_url(
            resolved_url,
            socket_connect_timeout=REDIS_TIMEOUT_SEC,
            socket_timeout=REDIS_TIMEOUT_SEC,
            decode_responses=True,
        )
    except Exception as exc:
        _redis_client = None
        raise RuntimeError(f"Redis client initialization failed ({type(exc).__name__})") from None


def get_redis() -> aioredis.Redis:
    """Return the initialized global async Redis client or fail closed."""
    if _redis_client is None:
        raise RuntimeError("Redis client is not initialized; call init_redis() first")
    return _redis_client


async def close_redis() -> None:
    """Gracefully close the global async Redis client and reset the handle."""
    global _redis_client
    if _redis_client is None:
        return
    client = _redis_client
    _redis_client = None
    await client.aclose()


class DeltaRateLimiter:
    """Atomic Redis Lua weighted sliding-window rate limiter for Delta REST calls."""

    def __init__(self, redis_client: aioredis.Redis) -> None:
        """Bind limiter to an async Redis client instance."""
        self._redis = redis_client

    async def acquire(self, weight: int = 1, scope: str = "global") -> bool:
        """Attempt to consume API weight across 1s and 5m windows atomically.

        Returns True when permitted, False when rate-limited or when Redis fails
        (fail-closed with ReasonCode.REDIS_UNAVAILABLE).
        """
        if weight <= 0:
            raise ValueError("weight must be positive")

        key_1s = f"{REDIS_KEY_1S_PREFIX}:{scope}"
        now = time.time()
        req_id = uuid.uuid4().hex

        try:
            eval_fn = cast(object, self._redis.eval)
            assert callable(eval_fn)
            allowed = await eval_fn(
                _RATE_LIMIT_LUA,
                2,
                key_1s,
                REDIS_KEY_5M,
                now,
                WINDOW_1S_SEC,
                LIMIT_1S_OPS,
                WINDOW_5M_SEC,
                LIMIT_5M_WEIGHT,
                weight,
                req_id,
            )
            return int(cast(int | str, allowed)) == 1
        except (RedisError, TimeoutError, OSError) as exc:
            logger.error(
                "redis_rate_limiter_unavailable",
                reason_code=ReasonCode.REDIS_UNAVAILABLE,
                error_type=type(exc).__name__,
                scope=scope,
            )
            return False
