"""Redis cache for pre-trade gate evaluations (fail-open read, fail-closed write log)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from shared.logging_config import get_logger
from shared.redis_client import get_redis

__all__ = [
    "GATE_CACHE_TIMEOUT_SEC",
    "MAX_GATE_CACHE_TTL_SEC",
    "MIN_GATE_CACHE_TTL_SEC",
    "build_gate_cache_key",
    "compute_gate_cache_ttl",
    "get_cached_gate",
    "set_cached_gate",
]

MIN_GATE_CACHE_TTL_SEC = 1
MAX_GATE_CACHE_TTL_SEC = 30
GATE_CACHE_TIMEOUT_SEC = 5.0

logger = get_logger(__name__)


def build_gate_cache_key(symbol: str, timeframe: str, config_version: str) -> str:
    """Build Redis cache key scoped by symbol, timeframe, and YAML config version."""
    return f"gate:{symbol}:{timeframe}:{config_version}"


def compute_gate_cache_ttl(cycle_seconds: int) -> int:
    """Compute gate cache TTL bounded to [1, min(cycle_seconds // 2, 30)] seconds."""
    return max(MIN_GATE_CACHE_TTL_SEC, min(cycle_seconds // 2, MAX_GATE_CACHE_TTL_SEC))


async def get_cached_gate(
    symbol: str,
    timeframe: str,
    config_version: str,
    *,
    redis_client: aioredis.Redis | None = None,
) -> dict[str, Any] | None:
    """Fetch cached gate evaluation; fail open returning None on any Redis/JSON error."""
    key = build_gate_cache_key(symbol, timeframe, config_version)
    try:
        client = redis_client if redis_client is not None else get_redis()
        raw = await asyncio.wait_for(client.get(key), timeout=GATE_CACHE_TIMEOUT_SEC)
        if not raw:
            return None
        parsed = json.loads(raw)
        if not isinstance(parsed, dict) or "passed" not in parsed:
            return None
        return parsed
    except (RedisError, TimeoutError, OSError, RuntimeError, json.JSONDecodeError, ValueError):
        return None


async def set_cached_gate(
    symbol: str,
    timeframe: str,
    config_version: str,
    result: dict[str, Any],
    ttl: int,
    *,
    redis_client: aioredis.Redis | None = None,
) -> None:
    """Store gate evaluation JSON in Redis with TTL; log ERROR on failure without raising."""
    key = build_gate_cache_key(symbol, timeframe, config_version)
    payload: dict[str, Any] = {
        "passed": bool(result["passed"]),
        "indicators": result.get("indicators", {}),
        "reason": result.get("reason"),
        "computed_at": result.get("computed_at") or datetime.now(UTC).isoformat(),
    }
    try:
        client = redis_client if redis_client is not None else get_redis()
        await asyncio.wait_for(
            client.set(key, json.dumps(payload), ex=ttl),
            timeout=GATE_CACHE_TIMEOUT_SEC,
        )
    except (RedisError, TimeoutError, OSError, RuntimeError, TypeError, ValueError) as exc:
        logger.error(
            "gate_cache_write_failed",
            key=key,
            error_type=type(exc).__name__,
        )
