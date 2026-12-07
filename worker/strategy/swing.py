"""First concrete trading strategy: SwingStrategy (1h trend-following + SMC)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from shared.constants.reason_codes import ReasonCode
from shared.schemas.aliases import Mode
from shared.schemas.candle import Candle
from shared.schemas.strategy_signal import StrategySignal
from shared.schemas.structure import StructureState
from worker.strategy.base import Strategy
from worker.strategy.regime import RegimeClassification
from worker.strategy.registry import register

__all__ = ["SwingStrategy"]


@register
class SwingStrategy(Strategy):
    """Swing mode (1h) strategy requiring matching trend direction and SMC confluence."""

    @classmethod
    def mode(cls) -> Mode:
        """Return trading mode 'swing'."""
        return "swing"

    async def evaluate(
        self,
        candles: Sequence[Candle],
        regime: RegimeClassification,
        structure: StructureState | None = None,
    ) -> StrategySignal:
        """Evaluate swing trade direction purely from candles, regime, and structure."""
        ts = (
            candles[-1].ts_utc
            if candles
            else (structure.ts_utc if structure is not None else datetime.now(UTC))
        )
        cfg_version = self.config.config_version

        if structure is None or structure.signal == "NONE":
            return StrategySignal(
                signal="NONE",
                confidence=0.0,
                reason_code=ReasonCode.STRUCTURE_NO_CONFLUENCE,
                strategy_mode="swing",
                config_version=cfg_version,
                ts_utc=ts,
            )

        if regime.regime == "TRENDING" and regime.direction == "UP" and structure.signal == "LONG":
            return StrategySignal(
                signal="LONG",
                confidence=structure.confluence_score,
                reason_code=None,
                strategy_mode="swing",
                config_version=cfg_version,
                ts_utc=ts,
            )

        if (
            regime.regime == "TRENDING"
            and regime.direction == "DOWN"
            and structure.signal == "SHORT"
        ):
            return StrategySignal(
                signal="SHORT",
                confidence=structure.confluence_score,
                reason_code=None,
                strategy_mode="swing",
                config_version=cfg_version,
                ts_utc=ts,
            )

        return StrategySignal(
            signal="NONE",
            confidence=0.0,
            reason_code=ReasonCode.REGIME_NO_TRADE,
            strategy_mode="swing",
            config_version=cfg_version,
            ts_utc=ts,
        )
