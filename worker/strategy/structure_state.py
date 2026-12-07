"""Fail-soft PostgreSQL persistence for pyvsmc structure_signals audit rows."""

from __future__ import annotations

from decimal import Decimal

from shared.logging_config import get_logger
from shared.schemas.strategy_config import StrategyConfig
from shared.schemas.structure import StructureState
from worker.db import execute

__all__ = ["save_structure_snapshot"]

_SCORE_PRECISION = 3
_PRICE_PRECISION = 6

_SQL_INSERT_STRUCTURE_SIGNAL = """
INSERT INTO structure_signals (
    symbol,
    mode,
    signal_type,
    sweep_type,
    sweep_level,
    ob_high,
    ob_low,
    confluence_score,
    confluence_passed,
    reason_code,
    ts_utc
)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
"""

logger = get_logger(__name__)


async def save_structure_snapshot(
    structure: StructureState,
    cfg: StrategyConfig | None = None,
) -> None:
    """Persist one structure_signals audit row; log WARNING without raising on DB errors."""
    _ = cfg
    sweep_level = (
        round(structure.sweep_level, _PRICE_PRECISION)
        if structure.sweep_level is not None
        else None
    )
    ob_high = (
        round(structure.ob_zone_high, _PRICE_PRECISION)
        if structure.ob_zone_high is not None
        else None
    )
    ob_low = (
        round(structure.ob_zone_low, _PRICE_PRECISION)
        if structure.ob_zone_low is not None
        else None
    )
    confluence_score = Decimal(str(round(structure.confluence_score, _SCORE_PRECISION)))
    confluence_passed = structure.signal != "NONE"
    reason_code = structure.reason_code.value if structure.reason_code is not None else None

    try:
        await execute(
            _SQL_INSERT_STRUCTURE_SIGNAL,
            structure.symbol,
            structure.mode,
            structure.signal,
            structure.sweep_type,
            sweep_level,
            ob_high,
            ob_low,
            confluence_score,
            confluence_passed,
            reason_code,
            structure.ts_utc,
        )
    except Exception:
        logger.warning(
            "save_structure_snapshot_failed",
            symbol=structure.symbol,
            exc_info=True,
        )
