"""Deterministic pre-trade gate evaluator checking 5 indicators vs YAML thresholds."""

from __future__ import annotations

from collections.abc import Sequence

from shared.constants.reason_codes import ReasonCode
from shared.schemas.candle import Candle
from shared.schemas.strategy_config import GateConfig
from worker.gates.indicators import compute_indicators

__all__ = ["GateBlockedError", "check_pre_trade_gate"]


class GateBlockedError(Exception):
    """Raised when all tracked symbols fail pre-trade gate thresholds."""

    def __init__(self, indicators: dict[str, float] | None = None) -> None:
        """Store canonical GATE_BLOCKED code and computed indicators."""
        self.reason_code = ReasonCode.GATE_BLOCKED
        self.indicators: dict[str, float] = dict(indicators) if indicators is not None else {}
        super().__init__(f"Pre-trade gate blocked: {self.reason_code}")


def check_pre_trade_gate(
    candles: Sequence[Candle],
    gate_cfg: GateConfig,
) -> tuple[ReasonCode | None, dict[str, float]]:
    """Evaluate 5 deterministic gate indicators against frozen GateConfig bounds."""
    indicators = compute_indicators(candles)
    if indicators is None:
        return (ReasonCode.GATE_BLOCKED, {})

    passed = (
        indicators["adx"] >= gate_cfg.adx_min
        and indicators["choppiness"] <= gate_cfg.choppiness_max
        and indicators["atr_ratio"] >= gate_cfg.atr_ratio_min
        and indicators["rvol"] >= gate_cfg.rvol_min
        and indicators["bb_width"] >= gate_cfg.bb_width_min
    )
    if passed:
        return (None, indicators)
    return (ReasonCode.GATE_BLOCKED, indicators)
