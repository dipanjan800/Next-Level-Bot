"""Offline unit tests for StrategyConfig schema and safe YAML config_loader."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from shared.constants.risk_limits import (
    KELLY_FRACTION_MAX,
    LEVERAGE_MAX,
    LLM_CALLS_PER_DAY_MAX,
    RISK_PER_TRADE_PCT_MAX,
)
from shared.schemas import StrategyConfig, load_strategy_config

_CONFIG_DIR = Path(__file__).resolve().parent.parent.parent.parent / "config"


def _load_raw_yaml(mode: str) -> dict[str, Any]:
    raw = yaml.safe_load((_CONFIG_DIR / f"strategy_{mode}.yaml").read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def _write_temp_yaml(tmp_path: Path, mode: str, data: dict[str, Any]) -> Path:
    path = tmp_path / f"strategy_{mode}.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return tmp_path


def test_load_scalping() -> None:
    """Loads config/strategy_scalping.yaml into a frozen StrategyConfig."""
    cfg = load_strategy_config("scalping")
    assert cfg.mode == "scalping"
    assert cfg.config_version == "v1"
    assert cfg.timeframe == "5m"
    assert cfg.cycle_seconds == 60


def test_load_intraday() -> None:
    """Loads config/strategy_intraday.yaml with expected timeframe and budget."""
    cfg = load_strategy_config("intraday")
    assert cfg.mode == "intraday"
    assert cfg.timeframe == "15m"
    assert cfg.advisory.llm_budget_seconds == 150


def test_load_swing() -> None:
    """Loads config/strategy_swing.yaml with swing lookbacks and budget."""
    cfg = load_strategy_config("swing")
    assert cfg.mode == "swing"
    assert cfg.timeframe == "1h"
    assert cfg.structure.sweep_lookback == 30
    assert cfg.advisory.llm_budget_seconds == 500


def test_all_three_configs_load() -> None:
    """All three v1 strategy YAMLs load cleanly within hard caps."""
    configs = [load_strategy_config(m) for m in ("scalping", "intraday", "swing")]
    assert [c.mode for c in configs] == ["scalping", "intraday", "swing"]
    assert all(isinstance(c, StrategyConfig) for c in configs)
    assert all(c.regime.atr_high_vol_threshold == 1.5 for c in configs)
    assert all(c.regime.atr_compressed_threshold == 0.8 for c in configs)
    assert [c.risk.expected_hold_hours for c in configs] == [0.5, 2.0, 24.0]


def test_config_is_frozen() -> None:
    """Mutating any StrategyConfig or nested sub-config attribute fails."""
    cfg = load_strategy_config("scalping")
    with pytest.raises((TypeError, ValidationError)):
        cfg.risk.kelly_fraction = 0.7
    with pytest.raises((TypeError, ValidationError)):
        cfg.gate.adx_min = 99.0


def test_mode_mismatch_raises(tmp_path: Path) -> None:
    """Loading a file whose mode differs from the requested mode raises ValueError."""
    data = _load_raw_yaml("intraday")
    _write_temp_yaml(tmp_path, "scalping", data)
    with pytest.raises(ValueError, match="mode mismatch"):
        load_strategy_config("scalping", config_dir=tmp_path)


def test_kelly_exceeds_cap_rejected(tmp_path: Path) -> None:
    """kelly_fraction above KELLY_FRACTION_MAX raises ValidationError."""
    data = _load_raw_yaml("scalping")
    data["risk"]["kelly_fraction"] = KELLY_FRACTION_MAX + 0.2
    _write_temp_yaml(tmp_path, "scalping", data)
    with pytest.raises(ValidationError):
        load_strategy_config("scalping", config_dir=tmp_path)


def test_risk_per_trade_exceeds_cap_rejected(tmp_path: Path) -> None:
    """risk_per_trade_pct above RISK_PER_TRADE_PCT_MAX raises ValidationError."""
    data = _load_raw_yaml("scalping")
    data["risk"]["risk_per_trade_pct"] = RISK_PER_TRADE_PCT_MAX + 0.01
    _write_temp_yaml(tmp_path, "scalping", data)
    with pytest.raises(ValidationError):
        load_strategy_config("scalping", config_dir=tmp_path)


def test_leverage_exceeds_cap_rejected(tmp_path: Path) -> None:
    """leverage_max above LEVERAGE_MAX raises ValidationError."""
    data = _load_raw_yaml("scalping")
    data["risk"]["leverage_max"] = LEVERAGE_MAX + 1.0
    _write_temp_yaml(tmp_path, "scalping", data)
    with pytest.raises(ValidationError):
        load_strategy_config("scalping", config_dir=tmp_path)


def test_llm_calls_per_day_exceeds_cap_rejected(tmp_path: Path) -> None:
    """llm_calls_per_day_max above LLM_CALLS_PER_DAY_MAX raises ValidationError."""
    data = _load_raw_yaml("scalping")
    data["advisory"]["llm_calls_per_day_max"] = LLM_CALLS_PER_DAY_MAX + 10
    _write_temp_yaml(tmp_path, "scalping", data)
    with pytest.raises(ValidationError):
        load_strategy_config("scalping", config_dir=tmp_path)


def test_hysteresis_exit_ge_entry_rejected(tmp_path: Path) -> None:
    """RegimeConfig rejects adx_trend_exit >= adx_trend_entry."""
    data = _load_raw_yaml("intraday")
    data["regime"]["adx_trend_exit"] = 25
    data["regime"]["adx_trend_entry"] = 25
    _write_temp_yaml(tmp_path, "intraday", data)
    with pytest.raises(ValidationError, match="hysteresis"):
        load_strategy_config("intraday", config_dir=tmp_path)


def test_rejects_atr_compressed_ge_high_vol(tmp_path: Path) -> None:
    """RegimeConfig rejects atr_compressed_threshold >= atr_high_vol_threshold."""
    data = _load_raw_yaml("intraday")
    data["regime"]["atr_compressed_threshold"] = 1.5
    data["regime"]["atr_high_vol_threshold"] = 1.5
    _write_temp_yaml(tmp_path, "intraday", data)
    with pytest.raises(ValidationError, match="atr_compressed_threshold < atr_high_vol_threshold"):
        load_strategy_config("intraday", config_dir=tmp_path)


def test_atr_sl_ge_tp_rejected(tmp_path: Path) -> None:
    """RiskConfig rejects atr_sl_multiplier >= atr_tp_multiplier."""
    data = _load_raw_yaml("intraday")
    data["risk"]["atr_sl_multiplier"] = 2.0
    data["risk"]["atr_tp_multiplier"] = 1.5
    _write_temp_yaml(tmp_path, "intraday", data)
    with pytest.raises(ValidationError, match="atr_sl_multiplier < atr_tp_multiplier"):
        load_strategy_config("intraday", config_dir=tmp_path)


def test_invalid_config_version_rejected(tmp_path: Path) -> None:
    """StrategyConfig rejects config_version not matching ^v[0-9]+$."""
    data = _load_raw_yaml("swing")
    data["config_version"] = "1"
    _write_temp_yaml(tmp_path, "swing", data)
    with pytest.raises(ValidationError):
        load_strategy_config("swing", config_dir=tmp_path)


def test_extra_field_rejected(tmp_path: Path) -> None:
    """Nested sub-models reject unknown keys via extra='forbid'."""
    data = _load_raw_yaml("scalping")
    data["gate"]["unknown_key"] = True
    _write_temp_yaml(tmp_path, "scalping", data)
    with pytest.raises(ValidationError):
        load_strategy_config("scalping", config_dir=tmp_path)


def test_missing_file_raises() -> None:
    """Missing strategy YAML raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        load_strategy_config("nonexistent")
