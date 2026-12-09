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
    "KILL_SL_TP_VERIFY_THRESHOLD",
    "SL_TP_VERIFY_KEY",
    "get_consecutive_errors",
    "record_order_failure",
    "record_order_success",
    "record_sl_tp_verify_api_error",
    "record_sl_tp_verify_success",
    "reset_sl_tp_verify_counter",
]

API_ERROR_COUNTER_KEY = "execution:api_errors:consecutive"
SL_TP_VERIFY_KEY = "sl_tp_verify:consecutive_api_errors"
KILL_API_ERRORS_THRESHOLD = 3
KILL_SL_TP_VERIFY_THRESHOLD = 3

logger = get_logger(__name__)


async def _delete_counter(key: str, *, log_event: str) -> None:
    """Delete a Redis counter key safely (never raises on Redis errors)."""
    try:
        redis = get_redis()
        await redis.delete(key)
    except (RedisError, RuntimeError, Exception) as exc:
        logger.warning(log_event, key=key, error_type=type(exc).__name__)


async def _incr_counter(key: str, *, log_event: str) -> int:
    """Increment a Redis counter key safely, returning 0 if Redis fails."""
    try:
        redis = get_redis()
        return int(await redis.incr(key))
    except (RedisError, RuntimeError, Exception) as exc:
        logger.error(log_event, key=key, error_type=type(exc).__name__)
        return 0


async def _reset_counter() -> None:
    """Delete the consecutive order error counter (safe on Redis error)."""
    await _delete_counter(API_ERROR_COUNTER_KEY, log_event="api_error_counter_reset_failed")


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
    count = await _incr_counter(API_ERROR_COUNTER_KEY, log_event="api_error_counter_incr_failed")
    if count == 0:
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


async def reset_sl_tp_verify_counter() -> None:
    """Delete consecutive SL/TP verification API error counter safely."""
    await _delete_counter(SL_TP_VERIFY_KEY, log_event="sl_tp_verify_counter_reset_failed")


async def record_sl_tp_verify_success() -> None:
    """Reset SL/TP verification consecutive API error counter on successful check."""
    await reset_sl_tp_verify_counter()


async def record_sl_tp_verify_api_error() -> int:
    """Increment consecutive SL/TP verification API error counter and return count."""
    return await _incr_counter(SL_TP_VERIFY_KEY, log_event="sl_tp_verify_counter_incr_failed")
