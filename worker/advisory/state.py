"""Fail-soft PostgreSQL persistence for advisory trade rationales."""

from __future__ import annotations

from shared.logging_config import get_logger
from shared.schemas.advisory import Advisory
from worker.db import execute

__all__ = ["save_advisory"]

_SQL_INSERT_ADVISORY = """
INSERT INTO advisories (
    symbol,
    mode,
    decision,
    bull_view,
    bear_view,
    risk_note,
    summary,
    provider,
    prompt_version,
    fallback_used,
    config_version,
    ts_utc
)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
"""

logger = get_logger(__name__)


async def save_advisory(advisory: Advisory) -> None:
    """Persist one Advisory row; log WARNING without raising on DB errors."""
    try:
        await execute(
            _SQL_INSERT_ADVISORY,
            advisory.symbol,
            advisory.mode,
            advisory.decision,
            advisory.bull_view,
            advisory.bear_view,
            advisory.risk_note,
            advisory.summary,
            advisory.provider,
            advisory.prompt_version,
            advisory.fallback_used,
            advisory.config_version,
            advisory.ts_utc,
        )
    except Exception:
        logger.warning(
            "save_advisory_failed",
            symbol=advisory.symbol,
            mode=advisory.mode,
            exc_info=True,
        )
