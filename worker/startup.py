"""Fail-closed startup checks executed before the worker scheduler starts.

Validates required environment variables, initializes the asyncpg pool,
checks singleton system_state halt status, and enforces YAML-vs-DB
config_version parity for all trading modes.
"""

from __future__ import annotations

import logging
import os

from shared.constants.db import SYSTEM_STATE_SINGLETON_ID
from shared.constants.reason_codes import ReasonCode
from shared.schemas.aliases import Mode
from shared.schemas.config_loader import load_strategy_config
from worker.db import fetch_one, init_pool

__all__ = [
    "MODES",
    "REQUIRED_ENV_VARS",
    "SYSTEM_STATE_SINGLETON_ID",
    "check_system_state",
    "perform_startup_checks",
    "validate_required_env",
    "verify_config_versions",
]

REQUIRED_ENV_VARS: tuple[str, ...] = ("SUPABASE_DB_URL", "DELTA_API_KEY", "DELTA_API_SECRET")
MODES: tuple[Mode, ...] = ("scalping", "intraday", "swing")
_PLACEHOLDER_ENV_VALUE = "REPLACE_ME"

_SQL_SYSTEM_STATE = "SELECT state, trading_halted, halt_reason FROM system_state WHERE id = $1"
_SQL_ACTIVE_CONFIG = (
    "SELECT config_version FROM config_versions WHERE mode = $1 AND is_active = true"
)

logger = logging.getLogger(__name__)


def validate_required_env() -> None:
    """Verify required runtime environment variables exist and are not placeholders."""
    for env_var in REQUIRED_ENV_VARS:
        value = os.environ.get(env_var, "").strip()
        if not value or value == _PLACEHOLDER_ENV_VALUE:
            raise RuntimeError(f"{ReasonCode.MISSING_ENV}: {env_var}")


async def check_system_state() -> None:
    """Read singleton system_state and log a warning if trading is halted."""
    row = await fetch_one(_SQL_SYSTEM_STATE, SYSTEM_STATE_SINGLETON_ID)
    if row is None:
        raise RuntimeError("system_state singleton row (id=1) missing")

    if bool(row["trading_halted"]):
        logger.warning(
            "STARTUP_HALTED: system_state is HALTED (state=%s, reason=%s). "
            "Worker will start but cycles will be blocked.",
            row["state"],
            row["halt_reason"],
        )


async def verify_config_versions() -> None:
    """Verify active DB config_version matches YAML config_version for all modes."""
    for mode in MODES:
        cfg = load_strategy_config(mode)
        row = await fetch_one(_SQL_ACTIVE_CONFIG, mode)
        if row is None:
            raise RuntimeError(
                f"{ReasonCode.CONFIG_VERSION_MISMATCH}: no active config in DB for mode={mode}"
            )
        db_version = str(row["config_version"])
        if db_version != cfg.config_version:
            raise RuntimeError(
                f"{ReasonCode.CONFIG_VERSION_MISMATCH}: mode={mode} "
                f"db={db_version} yaml={cfg.config_version}"
            )


async def perform_startup_checks() -> None:
    """Execute all fail-closed worker startup checks in strict order."""
    validate_required_env()
    await init_pool()
    await check_system_state()
    await verify_config_versions()
    logger.info("startup_checks_passed")
