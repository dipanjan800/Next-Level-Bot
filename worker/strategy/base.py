"""Abstract strategy contract and regime-guard evaluation wrapper."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import UTC, datetime

from shared.constants.reason_codes import ReasonCode
from shared.schemas.aliases import Mode
from shared.schemas.candle import Candle
from shared.schemas.strategy_config import StrategyConfig
from shared.schemas.strategy_signal import StrategySignal
from shared.schemas.structure import StructureState
from worker.strategy.regime import RegimeClassification

__all__ = [
    "BLOCKED_REGIMES",
    "Strategy",
    "evaluate_with_guards",
]

BLOCKED_REGIMES: frozenset[str] = frozenset({"HIGH_VOLATILITY", "NO_TRADE_ZONE"})


class Strategy(ABC):
    """Pure strategy interface consuming RegimeClassification and StructureState."""

    def __init__(self, config: StrategyConfig) -> None:
        """Bind immutable StrategyConfig and enforce matching strategy mode."""
        self._config = config
        if config.mode != self.mode():
            raise ValueError(f"Config mode {config.mode} != strategy mode {self.mode()}")

    @property
    def config(self) -> StrategyConfig:
        """Read-only strategy configuration."""
        return self._config

    @classmethod
    @abstractmethod
    def mode(cls) -> Mode:
        """Return trading mode implemented by this strategy ('scalping', 'intraday', 'swing')."""

    @abstractmethod
    async def evaluate(
        self,
        candles: Sequence[Candle],
        regime: RegimeClassification,
        structure: StructureState | None = None,
    ) -> StrategySignal:
        """Pure evaluation returning StrategySignal with zero network or DB I/O."""


async def evaluate_with_guards(
    strategy: Strategy,
    candles: Sequence[Candle],
    regime: RegimeClassification,
    structure: StructureState | None = None,
) -> StrategySignal:
    """Filter HIGH_VOLATILITY and NO_TRADE_ZONE before invoking strategy.evaluate()."""
    if regime.regime in BLOCKED_REGIMES:
        return StrategySignal(
            signal="NONE",
            confidence=0.0,
            reason_code=ReasonCode.REGIME_NO_TRADE,
            strategy_mode=strategy.mode(),
            config_version=strategy.config.config_version,
            ts_utc=datetime.now(UTC),
        )
    return await strategy.evaluate(candles, regime, structure)
