"""Atomic IST-keyed Redis quota tracker for daily (30) and weekly (180) LLM call caps."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from shared.constants.risk_limits import LLM_CALLS_PER_DAY_MAX, LLM_CALLS_PER_WEEK_MAX
from shared.logging_config import get_logger
from shared.redis_client import get_redis
from worker.risk.portfolio_risk import get_ist_day_start_utc, get_ist_week_start_utc

__all__ = [
    "DAILY_TTL_SEC",
    "IST",
    "LLM_DAY_KEY_PREFIX",
    "LLM_WEEK_KEY_PREFIX",
    "WEEKLY_TTL_SEC",
    "check_and_increment_quota",
    "get_quota_status",
]

IST = ZoneInfo("Asia/Kolkata")
LLM_DAY_KEY_PREFIX = "llm:calls:day"
LLM_WEEK_KEY_PREFIX = "llm:calls:week"
DAILY_TTL_SEC = 90_000
WEEKLY_TTL_SEC = 700_000

_LUA_QUOTA_CHECK = """
local day_key = KEYS[1]
local week_key = KEYS[2]
local daily_limit = tonumber(ARGV[1])
local weekly_limit = tonumber(ARGV[2])
local calls = tonumber(ARGV[3])
local daily_ttl = tonumber(ARGV[4])
local weekly_ttl = tonumber(ARGV[5])

local day_count = tonumber(redis.call('GET', day_key) or '0')
local week_count = tonumber(redis.call('GET', week_key) or '0')

if day_count + calls > daily_limit then
    return {0, day_count, week_count}
end
if week_count + calls > weekly_limit then
    return {0, day_count, week_count}
end

local new_day = redis.call('INCRBY', day_key, calls)
if redis.call('TTL', day_key) < 0 then
    redis.call('EXPIRE', day_key, daily_ttl)
end

local new_week = redis.call('INCRBY', week_key, calls)
if redis.call('TTL', week_key) < 0 then
    redis.call('EXPIRE', week_key, weekly_ttl)
end

return {1, new_day, new_week}
"""

logger = get_logger(__name__)


def _resolve_now_utc(now_utc: datetime | None) -> datetime:
    """Resolve optional UTC timestamp and fail on naive datetimes."""
    if now_utc is None:
        return datetime.now(UTC)
    if now_utc.tzinfo is None or now_utc.utcoffset() is None:
        raise ValueError("now_utc must be timezone-aware")
    return now_utc.astimezone(UTC)


def _get_ist_date_keys(now_utc: datetime | None = None) -> tuple[str, str]:
    """Return daily (YYYY-MM-DD) and ISO-weekly (YYYY-W##) Redis keys in IST."""
    resolved = _resolve_now_utc(now_utc)
    now_ist = resolved.astimezone(IST)
    day_str = now_ist.strftime("%Y-%m-%d")
    iso_year, iso_week, _ = now_ist.isocalendar()
    week_str = f"{iso_year}-W{iso_week:02d}"
    return (
        f"{LLM_DAY_KEY_PREFIX}:{day_str}",
        f"{LLM_WEEK_KEY_PREFIX}:{week_str}",
    )


async def check_and_increment_quota(
    calls: int = 1,
    redis_client: aioredis.Redis | None = None,
    now_utc: datetime | None = None,
) -> tuple[bool, str]:
    """Atomically reserve `calls` LLM slots across IST day/week limits; fail closed on Redis errors.

    Returns ``(allowed, detail)`` where ``detail`` is one of:
    ``"ok"``, ``"daily_exceeded"``, ``"weekly_exceeded"``, or ``"redis_unavailable"``.
    Quota exhaustion or Redis errors here MUST NOT increment the KILL_LLM_TIMEOUT counter.
    """
    if calls < 1:
        raise ValueError("calls must be >= 1")

    try:
        client = redis_client if redis_client is not None else get_redis()
    except RuntimeError:
        logger.error("quota_check_redis_uninitialized")
        return False, "redis_unavailable"

    day_key, week_key = _get_ist_date_keys(now_utc)

    try:
        eval_fn = cast(Callable[..., Awaitable[Any]], client.eval)
        raw_result = await eval_fn(
            _LUA_QUOTA_CHECK,
            2,
            day_key,
            week_key,
            LLM_CALLS_PER_DAY_MAX,
            LLM_CALLS_PER_WEEK_MAX,
            calls,
            DAILY_TTL_SEC,
            WEEKLY_TTL_SEC,
        )
        result = list(cast(list[Any] | tuple[Any, ...], raw_result))
        allowed = bool(int(result[0]))
        day_count = int(result[1])
        week_count = int(result[2])
    except (RedisError, TimeoutError, OSError, ValueError, TypeError, IndexError):
        logger.error("quota_check_redis_error", exc_info=True)
        return False, "redis_unavailable"

    if not allowed:
        if day_count + calls > LLM_CALLS_PER_DAY_MAX:
            return False, "daily_exceeded"
        return False, "weekly_exceeded"

    logger.info(
        "llm_quota_incremented",
        calls=calls,
        day_count=day_count,
        week_count=week_count,
    )
    return True, "ok"


async def get_quota_status(
    redis_client: aioredis.Redis | None = None,
    now_utc: datetime | None = None,
) -> dict[str, object]:
    """Return daily/weekly LLM quota usage and next UTC reset timestamps for dashboard display."""
    resolved = _resolve_now_utc(now_utc)
    daily_reset_utc = (get_ist_day_start_utc(resolved) + timedelta(days=1)).isoformat()
    weekly_reset_utc = (get_ist_week_start_utc(resolved) + timedelta(days=7)).isoformat()

    try:
        client = redis_client if redis_client is not None else get_redis()
    except RuntimeError:
        return {
            "available": False,
            "daily_used": 0,
            "daily_limit": LLM_CALLS_PER_DAY_MAX,
            "weekly_used": 0,
            "weekly_limit": LLM_CALLS_PER_WEEK_MAX,
            "daily_reset_utc": daily_reset_utc,
            "weekly_reset_utc": weekly_reset_utc,
        }

    day_key, week_key = _get_ist_date_keys(resolved)
    try:
        day_val = await client.get(day_key)
        week_val = await client.get(week_key)
    except (RedisError, TimeoutError, OSError):
        logger.warning("quota_status_redis_error", exc_info=True)
        return {
            "available": False,
            "daily_used": 0,
            "daily_limit": LLM_CALLS_PER_DAY_MAX,
            "weekly_used": 0,
            "weekly_limit": LLM_CALLS_PER_WEEK_MAX,
            "daily_reset_utc": daily_reset_utc,
            "weekly_reset_utc": weekly_reset_utc,
        }

    return {
        "available": True,
        "daily_used": int(day_val or 0),
        "daily_limit": LLM_CALLS_PER_DAY_MAX,
        "weekly_used": int(week_val or 0),
        "weekly_limit": LLM_CALLS_PER_WEEK_MAX,
        "daily_reset_utc": daily_reset_utc,
        "weekly_reset_utc": weekly_reset_utc,
    }
