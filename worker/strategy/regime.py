"""Three-layer market regime classifier with strict ADX entry/exit hysteresis."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from shared.constants.reason_codes import ReasonCode
from shared.schemas.aliases import Mode, RegimeType
from shared.schemas.candle import Candle
from shared.schemas.strategy_config import StrategyConfig
from worker.data.candle_buffer import CandleBuffer
from worker.gates.indicators import (
    MIN_CANDLES_FOR_REGIME,
    compute_indicators,
    compute_regime_indicators,
)
from worker.strategy.regime_state import get_previous_state

__all__ = [
    "HysteresisState",
    "RegimeClassification",
    "RegimeDirection",
    "RegimeNoTradeError",
    "classify_regime",
]

RegimeDirection = Literal["UP", "DOWN", "FLAT"]
HysteresisState = Literal["TREND_ACTIVE", "TREND_INACTIVE"]


@dataclass(frozen=True)
class RegimeClassification:
    """Single-timeframe regime verdict with ADX hysteresis state and direction."""

    symbol: str
    mode: Mode
    regime: RegimeType
    direction: RegimeDirection
    adx_value: float
    atr_ratio: float
    ema200_slope: float
    hysteresis_state: HysteresisState
    upper_tf_regime: RegimeType | None = None
    mtf_aligned: bool = True


class RegimeNoTradeError(Exception):
    """Raised when all gate-passing symbols classify into NO_TRADE_ZONE."""

    def __init__(self, reason_code: ReasonCode = ReasonCode.REGIME_NO_TRADE) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code.value)


def _fail_closed(symbol: str, mode: Mode) -> RegimeClassification:
    """Return conservative NO_TRADE_ZONE classification when inputs are insufficient."""
    return RegimeClassification(
        symbol=symbol,
        mode=mode,
        regime="NO_TRADE_ZONE",
        direction="FLAT",
        adx_value=0.0,
        atr_ratio=0.0,
        ema200_slope=0.0,
        hysteresis_state="TREND_INACTIVE",
        upper_tf_regime=None,
        mtf_aligned=True,
    )


def _classify_direction(slope: float, threshold: float) -> RegimeDirection:
    """Classify EMA200 slope against symmetric +/- threshold."""
    if slope > threshold:
        return "UP"
    if slope < -threshold:
        return "DOWN"
    return "FLAT"


def _apply_hysteresis(
    adx: float,
    was_active: bool,
    direction: RegimeDirection,
    entry_threshold: float,
    exit_threshold: float,
) -> tuple[HysteresisState, RegimeType]:
    """Apply strict > entry and < exit ADX hysteresis rules."""
    if was_active:
        if adx < exit_threshold:
            return ("TREND_INACTIVE", "RANGING")
        if direction == "FLAT":
            return ("TREND_ACTIVE", "NO_TRADE_ZONE")
        return ("TREND_ACTIVE", "TRENDING")

    if adx > entry_threshold:
        if direction == "FLAT":
            return ("TREND_ACTIVE", "NO_TRADE_ZONE")
        return ("TREND_ACTIVE", "TRENDING")
    if adx >= exit_threshold:
        return ("TREND_INACTIVE", "NO_TRADE_ZONE")
    return ("TREND_INACTIVE", "RANGING")


async def classify_regime(
    symbol: str,
    timeframe: str,
    cfg: StrategyConfig,
    candles: Sequence[Candle] | None = None,
    buffer: CandleBuffer | None = None,
) -> RegimeClassification:
    """Classify (symbol, timeframe) into one of the 4 RegimeType states using 3 layers."""
    resolved_candles = candles
    if resolved_candles is None and buffer is not None:
        resolved_candles = buffer.get_candles(
            symbol,
            timeframe,
            min_required=MIN_CANDLES_FOR_REGIME,
        )
    if not resolved_candles:
        return _fail_closed(symbol, cfg.mode)

    indicators = compute_indicators(resolved_candles)
    regime_indicators = compute_regime_indicators(
        resolved_candles,
        ema_period=cfg.regime.ema_period,
    )
    if indicators is None or regime_indicators is None:
        return _fail_closed(symbol, cfg.mode)

    adx = indicators["adx"]
    atr_ratio = indicators["atr_ratio"]
    slope = regime_indicators["ema200_slope"]
    direction = _classify_direction(slope, cfg.regime.ema_slope_threshold)

    previous_state = await get_previous_state(symbol, timeframe)
    was_active = (
        previous_state is not None and previous_state.get("hysteresis_state") == "TREND_ACTIVE"
    )

    hysteresis_state, regime = _apply_hysteresis(
        adx=adx,
        was_active=was_active,
        direction=direction,
        entry_threshold=cfg.regime.adx_trend_entry,
        exit_threshold=cfg.regime.adx_trend_exit,
    )

    # Layer 1 ATR volatility spike overrides trend/range verdicts.
    if atr_ratio > cfg.regime.atr_high_vol_threshold:
        regime = "HIGH_VOLATILITY"

    return RegimeClassification(
        symbol=symbol,
        mode=cfg.mode,
        regime=regime,
        direction=direction,
        adx_value=adx,
        atr_ratio=atr_ratio,
        ema200_slope=slope,
        hysteresis_state=hysteresis_state,
        upper_tf_regime=None,
        mtf_aligned=True,
    )
