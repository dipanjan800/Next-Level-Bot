"""Shared Pydantic v2 schemas and type aliases."""

from shared.schemas.advisory import Advisory
from shared.schemas.aliases import (
    AdvisoryDecision,
    HaltStateName,
    LLMProvider,
    Mode,
    RegimeType,
    SignalSide,
    UtcDatetime,
    ensure_utc_datetime,
)
from shared.schemas.config_loader import load_strategy_config
from shared.schemas.gate import GateSnapshot
from shared.schemas.halt import HaltState
from shared.schemas.position import Position
from shared.schemas.regime import Regime
from shared.schemas.strategy_config import (
    AdvisoryConfig,
    GateConfig,
    RegimeConfig,
    RiskConfig,
    StrategyConfig,
    StructureConfig,
)
from shared.schemas.strategy_signal import StrategySignal
from shared.schemas.structure import StructureState

__all__ = [
    "Advisory",
    "AdvisoryConfig",
    "AdvisoryDecision",
    "GateConfig",
    "GateSnapshot",
    "HaltState",
    "HaltStateName",
    "LLMProvider",
    "Mode",
    "Position",
    "Regime",
    "RegimeConfig",
    "RegimeType",
    "RiskConfig",
    "SignalSide",
    "StrategyConfig",
    "StrategySignal",
    "StructureConfig",
    "StructureState",
    "UtcDatetime",
    "ensure_utc_datetime",
    "load_strategy_config",
]
