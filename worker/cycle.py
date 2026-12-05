"""Deterministic trading cycle scaffold with fail-closed DB halt check.

Executes per scheduled tick (scalping 60s, intraday 180s, swing 600s).
Verifies system_state.trading_halted against PostgreSQL before running
downstream pipeline stages, and contains stage/DB exceptions so the
APScheduler worker survives to the next cycle.
"""

from __future__ import annotations

from datetime import UTC, datetime

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from shared.schemas.aliases import Mode
from worker.db import fetch_one

__all__ = ["SYSTEM_STATE_SINGLETON_ID", "run_cycle"]

SYSTEM_STATE_SINGLETON_ID = 1
_SQL_HALT_CHECK = "SELECT trading_halted, halt_reason FROM system_state WHERE id = $1"

logger = get_logger(__name__)


async def _stage_data(mode: Mode) -> None:
    """Placeholder for Phase 4 Delta candle ingestion and quality checks."""
    logger.info("cycle_stage", stage="data", mode=mode)


async def _stage_gate(mode: Mode) -> None:
    """Placeholder for Phase 5 deterministic pre-trade gate checks."""
    logger.info("cycle_stage", stage="gate", mode=mode)


async def _stage_regime(mode: Mode) -> None:
    """Placeholder for Phase 6 market regime classification."""
    logger.info("cycle_stage", stage="regime", mode=mode)


async def _stage_structure(mode: Mode) -> None:
    """Placeholder for Phase 7 pyvsmc sweep and order-block confluence."""
    logger.info("cycle_stage", stage="structure", mode=mode)


async def _stage_risk(mode: Mode) -> None:
    """Placeholder for Phase 8 portfolio limits and Kelly risk sizing."""
    logger.info("cycle_stage", stage="risk", mode=mode)


async def _stage_advisory(mode: Mode) -> None:
    """Placeholder for Phase 9 LangGraph advisory evaluation."""
    logger.info("cycle_stage", stage="advisory", mode=mode)


async def _stage_execution(mode: Mode) -> None:
    """Placeholder for Phase 10 Delta bracket order execution."""
    logger.info("cycle_stage", stage="execution", mode=mode)


async def run_cycle(mode: Mode) -> None:
    """Execute one fail-closed worker cycle for the given trading mode."""
    cycle_ts = datetime.now(UTC).isoformat()
    logger.info("cycle_start", mode=mode, cycle_ts=cycle_ts)

    try:
        logger.info("cycle_stage", stage="halt_check", mode=mode)
        row = await fetch_one(_SQL_HALT_CHECK, SYSTEM_STATE_SINGLETON_ID)
        if row is None:
            logger.warning(
                "cycle_aborted",
                mode=mode,
                outcome="ABORT",
                reason_code=ReasonCode.TRADING_HALTED,
                detail="system_state_missing",
            )
            return

        if bool(row["trading_halted"]):
            logger.info(
                "cycle_aborted",
                mode=mode,
                outcome="ABORT",
                reason_code=ReasonCode.TRADING_HALTED,
                halt_reason=row["halt_reason"],
            )
            return

        await _stage_data(mode)
        await _stage_gate(mode)
        await _stage_regime(mode)
        await _stage_structure(mode)
        await _stage_risk(mode)
        await _stage_advisory(mode)
        await _stage_execution(mode)

        logger.info("cycle_complete", mode=mode, outcome="COMPLETE")
    except Exception as exc:
        logger.error(
            "cycle_error",
            mode=mode,
            outcome="ABORT",
            error_type=type(exc).__name__,
            exc_info=True,
        )
