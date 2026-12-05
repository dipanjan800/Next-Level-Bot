"""Mocked unit tests for worker.data.redis_health fail-closed and auto-halt logic."""

from __future__ import annotations

import io
import json
from unittest.mock import AsyncMock, MagicMock, patch

from redis.exceptions import RedisError

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from worker.data.redis_health import (
    HALTED_AUTO_STATE,
    SYSTEM_STATE_SINGLETON_ID,
    RedisHealthMonitor,
)


async def test_health_monitor_pings_redis() -> None:
    """Healthy ping keeps monitor healthy and unblocked."""
    mock_redis = MagicMock()
    mock_redis.ping = AsyncMock(return_value=True)
    monitor = RedisHealthMonitor(mock_redis)

    await monitor.check_once()

    mock_redis.ping.assert_awaited_once()
    assert monitor.is_healthy is True
    assert monitor.is_blocked is False
    assert monitor.outage_started_at is None


async def test_health_monitor_does_not_halt_before_60s() -> None:
    """Outage >10s and <60s blocks entries with REDIS_UNAVAILABLE without DB halt."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_redis = MagicMock()
    mock_redis.ping = AsyncMock(side_effect=RedisError("redis_down"))
    monitor = RedisHealthMonitor(mock_redis)
    clock = iter([100.0, 130.0])

    with (
        patch("worker.data.redis_health.monotonic", side_effect=lambda: next(clock)),
        patch("worker.data.redis_health.execute", new=AsyncMock()) as mock_execute,
    ):
        await monitor.check_once()
        await monitor.check_once()

    mock_execute.assert_not_awaited()
    assert monitor.is_healthy is False
    assert monitor.is_blocked is True
    assert monitor.halt_triggered is False

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    warn_logs = [
        entry for entry in logs if entry.get("event") == "redis_unavailable_blocking_entries"
    ]
    assert len(warn_logs) == 1
    assert warn_logs[0]["level"] == "warning"
    assert warn_logs[0]["reason_code"] == ReasonCode.REDIS_UNAVAILABLE


async def test_health_monitor_halts_at_60s() -> None:
    """Outage >60s executes guarded HALTED_AUTO update once and sets halt_triggered."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_redis = MagicMock()
    mock_redis.ping = AsyncMock(side_effect=RedisError("redis_down"))
    monitor = RedisHealthMonitor(mock_redis)
    clock = iter([100.0, 165.0, 170.0])

    with (
        patch("worker.data.redis_health.monotonic", side_effect=lambda: next(clock)),
        patch("worker.data.redis_health.execute", new=AsyncMock()) as mock_execute,
    ):
        await monitor.check_once()
        await monitor.check_once()
        await monitor.check_once()

    mock_execute.assert_awaited_once()
    sql_arg, *params = mock_execute.call_args.args
    assert "UPDATE system_state" in sql_arg
    assert "AND trading_halted = false" in sql_arg
    assert "halt_cleared_at = NULL" in sql_arg
    assert "halt_cleared_by = NULL" in sql_arg
    assert params == [
        HALTED_AUTO_STATE,
        True,
        ReasonCode.REDIS_UNAVAILABLE.value,
        SYSTEM_STATE_SINGLETON_ID,
    ]
    assert monitor.halt_triggered is True


async def test_health_monitor_recovers_after_outage() -> None:
    """Successful ping after outage resets local health flags without clearing DB halt."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_redis = MagicMock()
    mock_redis.ping = AsyncMock(side_effect=[RedisError("down"), RedisError("down"), True])
    monitor = RedisHealthMonitor(mock_redis)
    clock = iter([100.0, 115.0, 120.0])

    with (
        patch("worker.data.redis_health.monotonic", side_effect=lambda: next(clock)),
        patch("worker.data.redis_health.execute", new=AsyncMock()) as mock_execute,
    ):
        await monitor.check_once()
        await monitor.check_once()
        assert monitor.is_blocked is True
        await monitor.check_once()

    mock_execute.assert_not_awaited()
    assert monitor.is_healthy is True
    assert monitor.is_blocked is False
    assert monitor.outage_started_at is None
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(entry.get("event") == "redis_health_recovered" for entry in logs)


async def test_health_monitor_catches_db_error_during_halt() -> None:
    """Database failure while persisting HALTED_AUTO logs error and does not crash."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_redis = MagicMock()
    mock_redis.ping = AsyncMock(side_effect=RedisError("down"))
    monitor = RedisHealthMonitor(mock_redis)
    clock = iter([100.0, 165.0])

    with (
        patch("worker.data.redis_health.monotonic", side_effect=lambda: next(clock)),
        patch(
            "worker.data.redis_health.execute",
            new=AsyncMock(side_effect=RuntimeError("db_unreachable")),
        ),
    ):
        await monitor.check_once()
        await monitor.check_once()

    assert monitor.halt_triggered is False
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    err_logs = [entry for entry in logs if entry.get("event") == "redis_halt_db_update_failed"]
    assert len(err_logs) == 1
    assert err_logs[0]["level"] == "error"
    assert err_logs[0]["error_type"] == "RuntimeError"
