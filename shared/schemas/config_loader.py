"""Safe YAML loader for immutable StrategyConfig files."""

import re
from pathlib import Path

import yaml

from shared.schemas.strategy_config import StrategyConfig

__all__ = ["load_strategy_config"]

_MODE_PATTERN = re.compile(r"^[a-z0-9_]+$")
_DEFAULT_CONFIG_DIR = Path(__file__).resolve().parent.parent.parent / "config"


def load_strategy_config(mode: str, config_dir: Path | None = None) -> StrategyConfig:
    """Load and validate config/strategy_{mode}.yaml into a frozen StrategyConfig."""
    if not _MODE_PATTERN.fullmatch(mode):
        raise ValueError(f"invalid strategy mode identifier: '{mode}'")

    base_dir = config_dir if config_dir is not None else _DEFAULT_CONFIG_DIR
    config_path = base_dir / f"strategy_{mode}.yaml"
    if not config_path.is_file():
        raise FileNotFoundError(f"strategy config not found: {config_path}")

    raw_text = config_path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text)
    if not isinstance(data, dict):
        raise ValueError("YAML must be a mapping")

    cfg = StrategyConfig.model_validate(data)
    if cfg.mode != mode:
        raise ValueError(f"mode mismatch: file says '{cfg.mode}', loader called with '{mode}'")
    return cfg
