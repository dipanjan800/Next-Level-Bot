"""LLM health coordinator mapping consecutive chain failures to KILL_LLM_TIMEOUT halt."""

from __future__ import annotations

import redis.asyncio as aioredis

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from worker.advisory.failure_counter import record_failure, record_success, reset_counter
from worker.risk.kill_switch import InvalidTransitionError, transition_to_halted_auto

__all__ = [
    "KILL_LLM_TIMEOUT_THRESHOLD",
    "on_llm_failure",
    "on_llm_success",
]

KILL_LLM_TIMEOUT_THRESHOLD = 2

logger = get_logger(__name__)


async def on_llm_success(redis_client: aioredis.Redis | None = None) -> None:
    """Call after ANY successful provider completion to reset consecutive failures."""
    await record_success(redis_client=redis_client)


async def on_llm_failure(redis_client: aioredis.Redis | None = None) -> None:
    """Only call on_llm_failure after an actual LLM attempt.

    Quota-exceeded and Redis-unavailable at quota-check are NOT LLM failures
    and MUST NOT invoke this function.

    When consecutive failures reach ``KILL_LLM_TIMEOUT_THRESHOLD`` (2), triggers
    ``HALTED_AUTO(KILL_LLM_TIMEOUT)`` and always resets the counter in ``finally``.
    """
    count = await record_failure(redis_client=redis_client)
    if count < KILL_LLM_TIMEOUT_THRESHOLD:
        return

    logger.error("kill_llm_timeout_threshold_reached", count=count)
    try:
        await transition_to_halted_auto(ReasonCode.KILL_LLM_TIMEOUT)
        logger.error("kill_llm_timeout_triggered", count=count)
    except InvalidTransitionError as exc:
        logger.warning("kill_llm_timeout_race", count=count, error=str(exc))
    except Exception:
        logger.error("kill_llm_timeout_halt_failed", count=count, exc_info=True)
    finally:
        await reset_counter(redis_client=redis_client)
