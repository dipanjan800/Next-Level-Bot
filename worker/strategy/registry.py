"""Decorator-based strategy class registry keyed by trading mode."""

from __future__ import annotations

import inspect

from worker.strategy.base import Strategy

__all__ = [
    "STRATEGY_REGISTRY",
    "VALID_STRATEGY_MODES",
    "get_strategy",
    "list_registered_modes",
    "register",
]

VALID_STRATEGY_MODES: frozenset[str] = frozenset({"scalping", "intraday", "swing"})
STRATEGY_REGISTRY: dict[str, type[Strategy]] = {}


def register(cls: type[Strategy]) -> type[Strategy]:
    """Validate and register a concrete Strategy subclass by its classmethod mode()."""
    if not isinstance(cls, type) or not issubclass(cls, Strategy) or cls is Strategy:
        raise TypeError(f"register() expected a Strategy subclass, got {cls}")
    if inspect.isabstract(cls):
        raise TypeError(f"Cannot register abstract class {cls.__name__}")

    mode_val = cls.mode()
    if mode_val not in VALID_STRATEGY_MODES:
        raise ValueError(f"Invalid mode {mode_val} from {cls.__name__}")
    if mode_val in STRATEGY_REGISTRY:
        existing = STRATEGY_REGISTRY[mode_val].__name__
        raise ValueError(f"Mode {mode_val} already registered by {existing}")

    STRATEGY_REGISTRY[mode_val] = cls
    return cls


def get_strategy(mode: str) -> type[Strategy]:
    """Return registered Strategy subclass for mode or raise KeyError."""
    if mode not in STRATEGY_REGISTRY:
        raise KeyError(f"No strategy registered for mode '{mode}'")
    return STRATEGY_REGISTRY[mode]


def list_registered_modes() -> list[str]:
    """Return sorted list of currently registered strategy mode names."""
    return sorted(STRATEGY_REGISTRY.keys())
