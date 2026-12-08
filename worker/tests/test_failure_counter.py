"""Unit tests for Task 9.1c-ii-a persistent Redis consecutive LLM failure counter."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import fakeredis.aioredis as fake_aioredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from worker.advisory.failure_counter import (
    LLM_FAILURE_COUNTER_KEY,
    get_failure_count,
    record_failure,
    record_success,
    reset_counter,
)

pytestmark = pytest.mark.unit


def _fake_redis() -> fake_aioredis.FakeRedis:
    return fake_aioredis.FakeRedis(decode_responses=True)


async def test_record_failure_increments_without_ttl() -> None:
    """record_failure increments counter atomically with no TTL (-1) so it survives restarts."""
    r = _fake_redis()
    assert await record_failure(redis_client=r) == 1
    assert await record_failure(redis_client=r) == 2
    assert await get_failure_count(redis_client=r) == 2
    assert await r.ttl(LLM_FAILURE_COUNTER_KEY) == -1
    await r.aclose()


async def test_record_success_resets_nonzero_and_zero_idempotently() -> None:
    """record_success clears existing failures and succeeds silently when already zero."""
    r = _fake_redis()
    await record_success(redis_client=r)  # already 0, no error
    assert await get_failure_count(redis_client=r) == 0

    await record_failure(redis_client=r)
    assert await get_failure_count(redis_client=r) == 1

    await record_success(redis_client=r)
    assert await get_failure_count(redis_client=r) == 0
    await r.aclose()


async def test_get_failure_count_default_zero() -> None:
    """Fresh Redis key returns 0 default failure count."""
    r = _fake_redis()
    assert await get_failure_count(redis_client=r) == 0
    await r.aclose()


async def test_reset_counter_clears() -> None:
    """reset_counter deletes key and returns count to 0."""
    r = _fake_redis()
    await record_failure(redis_client=r)
    await record_failure(redis_client=r)
    await reset_counter(redis_client=r)
    assert await get_failure_count(redis_client=r) == 0
    await r.aclose()


async def test_redis_error_returns_zero_safe() -> None:
    """Redis failures never crash caller; get/record_failure return 0 cleanly."""
    bad = MagicMock()
    bad.incr = AsyncMock(side_effect=RedisConnectionError("down"))
    bad.get = AsyncMock(side_effect=RedisConnectionError("down"))
    bad.delete = AsyncMock(side_effect=RedisConnectionError("down"))

    assert await record_failure(redis_client=bad) == 0
    assert await get_failure_count(redis_client=bad) == 0
    await record_success(redis_client=bad)
    await reset_counter(redis_client=bad)
