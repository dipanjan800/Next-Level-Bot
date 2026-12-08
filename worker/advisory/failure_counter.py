"""Persistent Redis counter for consecutive whole-chain LLM failures (no TTL)."""

from __future__ import annotations

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from shared.logging_config import get_logger
from shared.redis_client import get_redis

__all__ = [
    "LLM_FAILURE_COUNTER_KEY",
    "get_failure_count",
    "record_failure",
    "record_success",
    "reset_counter",
]

LLM_FAILURE_COUNTER_KEY = "llm:consecutive_failures"

logger = get_logger(__name__)


async def record_success(redis_client: aioredis.Redis | None = None) -> None:
    """Reset consecutive failure counter to zero (idempotent DELETE; fail-soft on Redis errors)."""
    try:
        client = redis_client if redis_client is not None else get_redis()
        deleted = int(await client.delete(LLM_FAILURE_COUNTER_KEY))
        if deleted > 0:
            logger.info("llm_failure_counter_reset")
    except (RedisError, OSError, RuntimeError):
        logger.error("failure_counter_reset_failed", exc_info=True)


async def record_failure(redis_client: aioredis.Redis | None = None) -> int:
    """Increment consecutive failure counter (persists across restarts; fail-safe 0 on error)."""
    try:
        client = redis_client if redis_client is not None else get_redis()
        count = int(await client.incr(LLM_FAILURE_COUNTER_KEY))
        logger.warning("llm_failure_counted", count=count)
        return count
    except (RedisError, OSError, RuntimeError):
        logger.error("failure_counter_incr_failed", exc_info=True)
        return 0


async def get_failure_count(redis_client: aioredis.Redis | None = None) -> int:
    """Return current consecutive failure count or 0 when unset/unavailable."""
    try:
        client = redis_client if redis_client is not None else get_redis()
        val = await client.get(LLM_FAILURE_COUNTER_KEY)
        return int(val or 0)
    except (RedisError, OSError, RuntimeError):
        return 0


async def reset_counter(redis_client: aioredis.Redis | None = None) -> None:
    """Explicitly clear consecutive failure counter after halt trigger."""
    try:
        client = redis_client if redis_client is not None else get_redis()
        await client.delete(LLM_FAILURE_COUNTER_KEY)
        logger.info("llm_failure_counter_force_reset")
    except (RedisError, OSError, RuntimeError):
        logger.error("failure_counter_reset_failed", exc_info=True)
