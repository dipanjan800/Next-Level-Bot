"""Seed active YAML strategy config versions into PostgreSQL config_versions.

Usage:
    python scripts/seed_config_versions.py
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path

from dotenv import load_dotenv

from shared.schemas.aliases import Mode
from shared.schemas.config_loader import load_strategy_config
from worker.db import DB_CONNECT_TIMEOUT_SEC, close_pool, get_pool, init_pool

__all__ = ["MODES", "compute_yaml_sha256", "seed_all_modes", "seed_mode"]

MODES: tuple[Mode, ...] = ("scalping", "intraday", "swing")
_DEFAULT_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
_SEED_NOTE = "Seeded via scripts/seed_config_versions.py"

_SQL_DEACTIVATE_OTHERS = """
UPDATE config_versions
SET is_active = false
WHERE mode = $1
  AND config_version <> $2
  AND is_active = true
"""

_SQL_UPSERT_ACTIVE = """
INSERT INTO config_versions (mode, config_version, yaml_sha256, is_active, notes, activated_at)
VALUES ($1, $2, $3, true, $4, NOW())
ON CONFLICT (mode, config_version) DO UPDATE
SET is_active = true,
    yaml_sha256 = EXCLUDED.yaml_sha256,
    notes = EXCLUDED.notes,
    activated_at = NOW()
"""

logger = logging.getLogger(__name__)


def compute_yaml_sha256(yaml_path: Path) -> str:
    """Compute canonical LF-normalized SHA-256 hex digest for a YAML file."""
    normalized = yaml_path.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


async def seed_mode(mode: Mode, config_dir: Path | None = None) -> tuple[str, str]:
    """Atomically deactivate older versions and upsert the active YAML version."""
    base_dir = config_dir if config_dir is not None else _DEFAULT_CONFIG_DIR
    cfg = load_strategy_config(mode, config_dir=base_dir)
    yaml_sha256 = compute_yaml_sha256(base_dir / f"strategy_{mode}.yaml")

    pool = get_pool()
    async with pool.acquire(timeout=DB_CONNECT_TIMEOUT_SEC) as conn, conn.transaction():
        await conn.execute(_SQL_DEACTIVATE_OTHERS, mode, cfg.config_version)
        await conn.execute(
            _SQL_UPSERT_ACTIVE,
            mode,
            cfg.config_version,
            yaml_sha256,
            _SEED_NOTE,
        )

    logger.info(
        "seeded_config_version mode=%s version=%s sha256=%s",
        mode,
        cfg.config_version,
        yaml_sha256,
    )
    return cfg.config_version, yaml_sha256


async def seed_all_modes(config_dir: Path | None = None) -> None:
    """Initialize DB pool, seed all strategy modes, and close the pool cleanly."""
    load_dotenv()
    await init_pool()
    try:
        for mode in MODES:
            await seed_mode(mode, config_dir=config_dir)
    finally:
        await close_pool()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    asyncio.run(seed_all_modes())
