"""Unit tests for Task 9.1c-ii-a atomic Redis LLM quota tracker using FakeRedis + Lua."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis as fake_aioredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from shared.constants.risk_limits import LLM_CALLS_PER_DAY_MAX, LLM_CALLS_PER_WEEK_MAX
from worker.advisory.quota import (
    DAILY_TTL_SEC,
    WEEKLY_TTL_SEC,
    _get_ist_date_keys,
    check_and_increment_quota,
    get_quota_status,
)

pytestmark = pytest.mark.unit


def _fake_redis() -> fake_aioredis.FakeRedis:
    return fake_aioredis.FakeRedis(decode_responses=True)


async def test_quota_first_call_allowed() -> None:
    """First call sets both IST daily and weekly counters to 1 with expected TTLs."""
    r = _fake_redis()
    now = datetime(2026, 12, 8, 5, 0, tzinfo=UTC)  # 10:30 IST

    allowed, detail = await check_and_increment_quota(calls=1, redis_client=r, now_utc=now)
    assert allowed is True
    assert detail == "ok"

    day_key, week_key = _get_ist_date_keys(now)
    assert await r.get(day_key) == "1"
    assert await r.get(week_key) == "1"
    assert 0 < await r.ttl(day_key) <= DAILY_TTL_SEC
    assert 0 < await r.ttl(week_key) <= WEEKLY_TTL_SEC
    await r.aclose()


async def test_quota_daily_limit_at_30() -> None:
    """Allows 30 calls in a day and rejects the 31st with 'daily_exceeded'."""
    r = _fake_redis()
    now = datetime(2026, 12, 8, 5, 0, tzinfo=UTC)

    for _ in range(LLM_CALLS_PER_DAY_MAX):
        ok, _ = await check_and_increment_quota(calls=1, redis_client=r, now_utc=now)
        assert ok is True

    allowed, detail = await check_and_increment_quota(calls=1, redis_client=r, now_utc=now)
    assert allowed is False
    assert detail == "daily_exceeded"
    await r.aclose()


async def test_quota_weekly_limit_at_180() -> None:
    """Across multiple IST days inside one week, 180 calls pass and 181st hits weekly limit."""
    r = _fake_redis()
    monday = datetime(2026, 12, 7, 5, 0, tzinfo=UTC)  # 2026-W50 Monday

    for day_offset in range(6):
        day_ts = monday + timedelta(days=day_offset)
        for _ in range(LLM_CALLS_PER_DAY_MAX):
            ok, _ = await check_and_increment_quota(calls=1, redis_client=r, now_utc=day_ts)
            assert ok is True

    sunday = monday + timedelta(days=6)
    allowed, detail = await check_and_increment_quota(calls=1, redis_client=r, now_utc=sunday)
    assert allowed is False
    assert detail == "weekly_exceeded"
    await r.aclose()


async def test_quota_calls_3_atomic_reservation_and_no_partial_increment() -> None:
    """Reserving calls=3 works cleanly and rejects without partial update when <3 slots remain."""
    r = _fake_redis()
    now = datetime(2026, 12, 8, 5, 0, tzinfo=UTC)
    day_key, week_key = _get_ist_date_keys(now)

    # Consume 28 calls (leaving 2 daily slots)
    ok, _ = await check_and_increment_quota(calls=28, redis_client=r, now_utc=now)
    assert ok is True
    assert await r.get(day_key) == "28"
    assert await r.get(week_key) == "28"

    # Attempt calls=3 -> must fail cleanly WITHOUT incrementing either key
    allowed, detail = await check_and_increment_quota(calls=3, redis_client=r, now_utc=now)
    assert allowed is False
    assert detail == "daily_exceeded"
    assert await r.get(day_key) == "28"
    assert await r.get(week_key) == "28"
    await r.aclose()


def test_quota_ist_date_and_iso_year_boundary() -> None:
    """IST rollover at 18:30 UTC changes day key; Dec 30 2024 uses ISO year 2025-W01."""
    before_midnight_ist = datetime(2026, 12, 8, 18, 29, tzinfo=UTC)  # Dec 8 23:59 IST
    after_midnight_ist = datetime(2026, 12, 8, 18, 30, tzinfo=UTC)  # Dec 9 00:00 IST
    assert _get_ist_date_keys(before_midnight_ist)[0] == "llm:calls:day:2026-12-08"
    assert _get_ist_date_keys(after_midnight_ist)[0] == "llm:calls:day:2026-12-09"

    # Monday 2024-12-30 belongs to ISO week 2025-W01
    iso_boundary = datetime(2024, 12, 30, 5, 0, tzinfo=UTC)
    day_key, week_key = _get_ist_date_keys(iso_boundary)
    assert day_key == "llm:calls:day:2024-12-30"
    assert week_key == "llm:calls:week:2025-W01"


async def test_quota_redis_error_fails_closed() -> None:
    """RedisError during Lua eval returns (False, 'redis_unavailable')."""
    bad_client = MagicMock()
    bad_client.eval = AsyncMock(side_effect=RedisConnectionError("redis down"))

    allowed, detail = await check_and_increment_quota(calls=3, redis_client=bad_client)
    assert allowed is False
    assert detail == "redis_unavailable"


async def test_quota_redis_uninitialized_fails_closed() -> None:
    """Uninitialized global Redis client fails closed with 'redis_unavailable'."""
    with patch("worker.advisory.quota.get_redis", side_effect=RuntimeError("not initialized")):
        allowed, detail = await check_and_increment_quota(calls=1)

    assert allowed is False
    assert detail == "redis_unavailable"


async def test_get_quota_status_returns_counts() -> None:
    """get_quota_status reports current IST daily/weekly usage and reset timestamps."""
    r = _fake_redis()
    now = datetime(2026, 12, 8, 5, 0, tzinfo=UTC)
    await check_and_increment_quota(calls=6, redis_client=r, now_utc=now)

    status = await get_quota_status(redis_client=r, now_utc=now)
    assert status["available"] is True
    assert status["daily_used"] == 6
    assert status["daily_limit"] == LLM_CALLS_PER_DAY_MAX
    assert status["weekly_used"] == 6
    assert status["weekly_limit"] == LLM_CALLS_PER_WEEK_MAX
    assert status["daily_reset_utc"] == "2026-12-08T18:30:00+00:00"
    assert status["weekly_reset_utc"] == "2026-12-13T18:30:00+00:00"
    await r.aclose()
