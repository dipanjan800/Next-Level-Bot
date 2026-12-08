"""Redis-backed consecutive API error counter tripping KILL_API_ERRORS at 3 failures."""

from __future__ import annotations

from redis.exceptions import RedisError

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from shared.redis_client import get_redis
from worker.risk.kill_switch import transition_to_halted_auto

__all__ = [
    "API_ERROR_COUNTER_KEY",
    "KILL_API_ERRORS_THRESHOLD",
    "get_consecutive_errors",
    "record_order_failure",
    "record_order_success",
]

API_ERROR_COUNTER_KEY = "execution:api_errors:consecutive"
KILL_API_ERRORS_THRESHOLD = 3

logger = get_logger(__name__)


async def _reset_counter() -> None:
    """Delete the consecutive order error counter (safe on Redis error)."""
    try:
        redis = get_redis()
        await redis.delete(API_ERROR_COUNTER_KEY)
    except (RedisError, RuntimeError, Exception) as exc:
        logger.warning(
            "api_error_counter_reset_failed",
            error_type=type(exc).__name__,
        )


async def record_order_success() -> None:
    """Reset the consecutive order API error counter to zero after a successful order."""
    await _reset_counter()


async def get_consecutive_errors() -> int:
    """Return current consecutive order API error count (0 if unset or Redis unavailable)."""
    try:
        redis = get_redis()
        raw = await redis.get(API_ERROR_COUNTER_KEY)
    except (RedisError, RuntimeError, Exception) as exc:
        logger.warning("api_error_counter_read_failed", error_type=type(exc).__name__)
        return 0
    if raw is None:
        return 0
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


async def record_order_failure() -> int:
    """Increment consecutive API error counter and halt with KILL_API_ERRORS at threshold."""
    try:
        redis = get_redis()
        count = int(await redis.incr(API_ERROR_COUNTER_KEY))
    except (RedisError, RuntimeError, Exception) as exc:
        logger.error("api_error_counter_incr_failed", error_type=type(exc).__name__)
        return 0

    if count >= KILL_API_ERRORS_THRESHOLD:
        try:
            await transition_to_halted_auto(ReasonCode.KILL_API_ERRORS)
        except Exception as exc:
            logger.warning(
                "kill_api_errors_halt_skipped",
                reason_code=ReasonCode.KILL_API_ERRORS.value,
                error_type=type(exc).__name__,
            )
        finally:
            await _reset_counter()

    return count
