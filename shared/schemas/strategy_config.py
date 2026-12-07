"""Immutable strategy configuration loaded from config/strategy_{mode}.yaml.

Validated at startup; hard caps in shared/constants/risk_limits.py cannot be exceeded.
"""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.constants.risk_limits import (
    KELLY_FRACTION_MAX,
    LEVERAGE_MAX,
    LLM_CALLS_PER_DAY_MAX,
    RISK_PER_TRADE_PCT_MAX,
)
from shared.schemas.aliases import Mode

__all__ = [
    "AdvisoryConfig",
    "GateConfig",
    "RegimeConfig",
    "RiskConfig",
    "StrategyConfig",
    "StructureConfig",
]


class GateConfig(BaseModel):
    """Pre-trade deterministic gate indicator thresholds."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    adx_min: float = Field(ge=0, le=100)
    choppiness_max: float = Field(ge=0, le=100)
    atr_ratio_min: float = Field(ge=0)
    rvol_min: float = Field(ge=0)
    bb_width_min: float = Field(ge=0, le=1)


class RegimeConfig(BaseModel):
    """Market regime classifier thresholds with hysteresis enforcement."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    adx_trend_entry: float = Field(ge=0, le=100)
    adx_trend_exit: float = Field(ge=0, le=100)
    atr_compressed_threshold: float = Field(gt=0)
    atr_high_vol_threshold: float = Field(gt=0)
    ema_period: int = Field(ge=10, le=500)
    ema_slope_threshold: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _validate_hysteresis(self) -> Self:
        if self.adx_trend_exit >= self.adx_trend_entry:
            raise ValueError("hysteresis requires adx_trend_exit < adx_trend_entry")
        if self.atr_compressed_threshold >= self.atr_high_vol_threshold:
            raise ValueError("atr_compressed_threshold < atr_high_vol_threshold required")
        return self


class StructureConfig(BaseModel):
    """pyvsmc liquidity-sweep and order-block confluence settings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sweep_lookback: int = Field(ge=5, le=100)
    ob_lookback: int = Field(ge=3, le=50)
    zone_mode: Literal["body", "full", "mean_threshold"]
    confluence_min_score: float = Field(ge=0, le=1)


class RiskConfig(BaseModel):
    """Per-mode risk sizing bounded by immutable shared.constants.risk_limits caps."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kelly_fraction: float = Field(gt=0, le=KELLY_FRACTION_MAX)
    risk_per_trade_pct: float = Field(gt=0, le=RISK_PER_TRADE_PCT_MAX)
    atr_sl_multiplier: float = Field(gt=0, le=10)
    atr_tp_multiplier: float = Field(gt=0, le=20)
    expected_hold_hours: float = Field(gt=0)
    leverage_max: float = Field(gt=0, le=LEVERAGE_MAX)

    @model_validator(mode="after")
    def _validate_sl_lt_tp(self) -> Self:
        if self.atr_sl_multiplier >= self.atr_tp_multiplier:
            raise ValueError("atr_sl_multiplier < atr_tp_multiplier required")
        return self


class AdvisoryConfig(BaseModel):
    """Advisory LLM cycle budget and daily call ceiling."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    llm_budget_seconds: int = Field(gt=0, le=600)
    llm_calls_per_day_max: int = Field(gt=0, le=LLM_CALLS_PER_DAY_MAX)


class StrategyConfig(BaseModel):
    """Top-level immutable strategy configuration validated at startup."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    config_version: str = Field(pattern=r"^v[0-9]+$")
    mode: Mode
    timeframe: str = Field(pattern=r"^[0-9]+[mhd]$")
    cycle_seconds: int = Field(gt=0, le=3600)
    gate: GateConfig
    regime: RegimeConfig
    structure: StructureConfig
    risk: RiskConfig
    advisory: AdvisoryConfig
