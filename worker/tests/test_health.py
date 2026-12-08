"""Unit tests for Task 9.1c-ii-a LLM health coordinator (KILL_LLM_TIMEOUT)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import fakeredis.aioredis as fake_aioredis
import pytest

from shared.constants.reason_codes import ReasonCode
from worker.advisory.failure_counter import get_failure_count, record_failure
from worker.advisory.health import (
    KILL_LLM_TIMEOUT_THRESHOLD,
    on_llm_failure,
    on_llm_success,
)
from worker.risk.kill_switch import InvalidTransitionError

pytestmark = pytest.mark.unit


def _fake_redis() -> fake_aioredis.FakeRedis:
    return fake_aioredis.FakeRedis(decode_responses=True)


async def test_on_llm_success_resets_counter() -> None:
    """Any chain success resets accumulated failure counter back to 0."""
    r = _fake_redis()
    await record_failure(redis_client=r)
    assert await get_failure_count(redis_client=r) == 1

    await on_llm_success(redis_client=r)
    assert await get_failure_count(redis_client=r) == 0
    await r.aclose()


async def test_on_llm_failure_below_threshold_no_halt() -> None:
    """Single consecutive failure (< 2) increments counter without tripping halt."""
    r = _fake_redis()
    with patch("worker.advisory.health.transition_to_halted_auto", AsyncMock()) as mock_halt:
        await on_llm_failure(redis_client=r)

    assert KILL_LLM_TIMEOUT_THRESHOLD == 2
    assert await get_failure_count(redis_client=r) == 1
    mock_halt.assert_not_awaited()
    await r.aclose()


async def test_on_llm_failure_at_threshold_triggers_halt_and_resets() -> None:
    """Second consecutive failure trips HALTED_AUTO(KILL_LLM_TIMEOUT) and clears counter."""
    r = _fake_redis()
    with patch(
        "worker.advisory.health.transition_to_halted_auto", AsyncMock(return_value=True)
    ) as mock_halt:
        await on_llm_failure(redis_client=r)
        mock_halt.assert_not_awaited()
        await on_llm_failure(redis_client=r)

    mock_halt.assert_awaited_once_with(ReasonCode.KILL_LLM_TIMEOUT)
    assert await get_failure_count(redis_client=r) == 0
    await r.aclose()


async def test_on_llm_failure_halt_race_still_resets() -> None:
    """InvalidTransitionError race during halt still resets counter via finally."""
    r = _fake_redis()
    await record_failure(redis_client=r)  # count=1

    with patch(
        "worker.advisory.health.transition_to_halted_auto",
        AsyncMock(side_effect=InvalidTransitionError("already halted")),
    ):
        await on_llm_failure(redis_client=r)

    assert await get_failure_count(redis_client=r) == 0
    await r.aclose()


async def test_on_llm_failure_halt_db_error_still_resets() -> None:
    """Unexpected DB exception during halt transition logs and still resets counter."""
    r = _fake_redis()
    await record_failure(redis_client=r)  # count=1

    with patch(
        "worker.advisory.health.transition_to_halted_auto",
        AsyncMock(side_effect=RuntimeError("db down")),
    ):
        await on_llm_failure(redis_client=r)

    assert await get_failure_count(redis_client=r) == 0
    await r.aclose()
