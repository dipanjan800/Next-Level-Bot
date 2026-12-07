"""Background Redis health monitor with 10s fail-closed block and 60s auto-halt.

Periodically pings Redis every 5s. If an outage exceeds 10s, entries are blocked
fail-closed (ReasonCode.REDIS_UNAVAILABLE). If an outage exceeds 60s, the
monitor persists HALTED_AUTO into singleton PostgreSQL system_state while
preserving any existing halt via WHERE id = 1 AND trading_halted = false.
"""

from __future__ import annotations

import asyncio
from time import monotonic

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from shared.constants.db import SYSTEM_STATE_SINGLETON_ID
from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from worker.db import execute

__all__ = [
    "DEFAULT_PING_INTERVAL_SEC",
    "DEFAULT_PING_TIMEOUT_SEC",
    "DEFAULT_THRESHOLD_HALT_SEC",
    "DEFAULT_THRESHOLD_WARN_SEC",
    "HALTED_AUTO_STATE",
    "SYSTEM_STATE_SINGLETON_ID",
    "RedisHealthMonitor",
]

DEFAULT_PING_INTERVAL_SEC = 5.0
DEFAULT_PING_TIMEOUT_SEC = 5.0
DEFAULT_THRESHOLD_WARN_SEC = 10.0
DEFAULT_THRESHOLD_HALT_SEC = 60.0
HALTED_AUTO_STATE = "HALTED_AUTO"

_SQL_TRIGGER_AUTO_HALT = """
UPDATE system_state
SET state = $1,
    trading_halted = $2,
    halt_reason = $3,
    halt_triggered_at = NOW(),
    halt_cleared_at = NULL,
    halt_cleared_by = NULL,
    ts_utc = NOW(),
    updated_at = NOW()
WHERE id = $4
  AND trading_halted = false
"""

logger = get_logger(__name__)


class RedisHealthMonitor:
    """Periodic Redis heartbeat monitor enforcing fail-closed and HALTED_AUTO."""

    def __init__(
        self,
        redis_client: aioredis.Redis,
        ping_interval_sec: float = DEFAULT_PING_INTERVAL_SEC,
        threshold_warn_sec: float = DEFAULT_THRESHOLD_WARN_SEC,
        threshold_halt_sec: float = DEFAULT_THRESHOLD_HALT_SEC,
        ping_timeout_sec: float = DEFAULT_PING_TIMEOUT_SEC,
    ) -> None:
        """Initialize monitor thresholds and healthy default state."""
        self._redis = redis_client
        self.ping_interval_sec = ping_interval_sec
        self.threshold_warn_sec = threshold_warn_sec
        self.threshold_halt_sec = threshold_halt_sec
        self.ping_timeout_sec = ping_timeout_sec

        self.is_healthy = True
        self.is_blocked = False
        self.outage_started_at: float | None = None
        self.halt_triggered = False
        self._stopped = False

    async def _persist_auto_halt(self, outage_sec: float) -> None:
        """Persist HALTED_AUTO into singleton system_state without crashing on DB errors."""
        try:
            await execute(
                _SQL_TRIGGER_AUTO_HALT,
                HALTED_AUTO_STATE,
                True,
                ReasonCode.REDIS_UNAVAILABLE.value,
                SYSTEM_STATE_SINGLETON_ID,
            )
            self.halt_triggered = True
            logger.error(
                "redis_outage_triggered_auto_halt",
                reason_code=ReasonCode.REDIS_UNAVAILABLE,
                state=HALTED_AUTO_STATE,
                outage_sec=round(outage_sec, 2),
            )
        except Exception as exc:
            logger.error(
                "redis_halt_db_update_failed",
                reason_code=ReasonCode.REDIS_UNAVAILABLE,
                error_type=type(exc).__name__,
                outage_sec=round(outage_sec, 2),
                exc_info=True,
            )

    async def check_once(self) -> None:
        """Run one Redis ping check and update fail-closed / HALTED_AUTO state."""
        try:
            await asyncio.wait_for(self._redis.ping(), timeout=self.ping_timeout_sec)
        except (RedisError, TimeoutError, OSError) as exc:
            now = monotonic()
            if self.outage_started_at is None:
                self.outage_started_at = now
            elapsed = now - self.outage_started_at
            self.is_healthy = False

            if elapsed > self.threshold_warn_sec:
                self.is_blocked = True
                logger.warning(
                    "redis_unavailable_blocking_entries",
                    reason_code=ReasonCode.REDIS_UNAVAILABLE,
                    error_type=type(exc).__name__,
                    outage_sec=round(elapsed, 2),
                )

            if elapsed > self.threshold_halt_sec and not self.halt_triggered:
                await self._persist_auto_halt(elapsed)
            return

        if self.outage_started_at is not None or not self.is_healthy:
            outage_sec = (
                round(monotonic() - self.outage_started_at, 2)
                if self.outage_started_at is not None
                else 0.0
            )
            self.is_healthy = True
            self.is_blocked = False
            self.outage_started_at = None
            self.halt_triggered = False
            logger.info("redis_health_recovered", outage_sec=outage_sec)

    async def run(self) -> None:
        """Continuously monitor Redis health until stopped or cancelled."""
        self._stopped = False
        try:
            while not self._stopped:
                await self.check_once()
                if self._stopped:
                    break
                await asyncio.sleep(self.ping_interval_sec)
        except asyncio.CancelledError:
            logger.info("redis_health_cancelled")
            return

    def stop(self) -> None:
        """Signal the health monitor loop to exit cleanly."""
        self._stopped = True
        logger.info("redis_health_stop_requested")
