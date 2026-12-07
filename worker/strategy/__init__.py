"""Market regime classification, MTF conflict resolution, and strategy contract package."""

from worker.strategy.base import Strategy, evaluate_with_guards
from worker.strategy.mtf_resolver import MTFConflictError, check_mtf_alignment
from worker.strategy.regime import RegimeClassification, RegimeNoTradeError, classify_regime
from worker.strategy.registry import (
    STRATEGY_REGISTRY,
    get_strategy,
    list_registered_modes,
    register,
)
from worker.strategy.structure import StructureNoConfluenceError, detect_structure
from worker.strategy.structure_state import save_structure_snapshot
from worker.strategy.swing import SwingStrategy

__all__ = [
    "STRATEGY_REGISTRY",
    "MTFConflictError",
    "RegimeClassification",
    "RegimeNoTradeError",
    "Strategy",
    "StructureNoConfluenceError",
    "SwingStrategy",
    "check_mtf_alignment",
    "classify_regime",
    "detect_structure",
    "evaluate_with_guards",
    "get_strategy",
    "list_registered_modes",
    "register",
    "save_structure_snapshot",
]
