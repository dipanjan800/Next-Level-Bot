"""Deterministic pre-trade technical indicator calculations.

Computes ADX(14), Choppiness Index(14), ATR(14) + ATR MA(50) ratio, RVOL(20),
and fractional Bollinger Band Width(20, 2). Always fails closed returning None
if fewer than MIN_CANDLES_FOR_INDICATORS bars exist or any result is non-finite.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import pandas as pd
from ta.trend import ADXIndicator  # type: ignore[import-untyped]  # ta ships no py.typed stubs
from ta.volatility import (  # type: ignore[import-untyped]  # ta ships no py.typed stubs
    AverageTrueRange,
    BollingerBands,
)

from shared.logging_config import get_logger
from shared.schemas.candle import Candle

__all__ = [
    "ADX_PERIOD",
    "ATR_MA_PERIOD",
    "ATR_PERIOD",
    "BB_PERIOD",
    "BB_STD",
    "CHOP_PERIOD",
    "EMA_PERIOD_DEFAULT",
    "EMA_SLOPE_LOOKBACK",
    "MIN_CANDLES_FOR_INDICATORS",
    "MIN_CANDLES_FOR_REGIME",
    "RVOL_PERIOD",
    "compute_indicators",
    "compute_regime_indicators",
]

ADX_PERIOD = 14
ATR_PERIOD = 14
ATR_MA_PERIOD = 50
BB_PERIOD = 20
BB_STD = 2
CHOP_PERIOD = 14
EMA_PERIOD_DEFAULT = 200
EMA_SLOPE_LOOKBACK = 10
RVOL_PERIOD = 20

MIN_CANDLES_FOR_INDICATORS = 100
MIN_CANDLES_FOR_REGIME = EMA_PERIOD_DEFAULT + EMA_SLOPE_LOOKBACK + 1
_CHOP_SCALE = 100.0

logger = get_logger(__name__)


def _compute_choppiness(
    high: pd.Series[float],
    low: pd.Series[float],
    close: pd.Series[float],
) -> float | None:
    """Compute 14-period Choppiness Index; return None on zero range or invalid math."""
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    sum_tr = float(tr.rolling(CHOP_PERIOD).sum().iloc[-1])
    high_max = float(high.rolling(CHOP_PERIOD).max().iloc[-1])
    low_min = float(low.rolling(CHOP_PERIOD).min().iloc[-1])
    hl_range = high_max - low_min
    if not (math.isfinite(sum_tr) and math.isfinite(hl_range)) or hl_range <= 0 or sum_tr <= 0:
        return None
    return _CHOP_SCALE * math.log10(sum_tr / hl_range) / math.log10(CHOP_PERIOD)


def compute_indicators(candles: Sequence[Candle]) -> dict[str, float] | None:
    """Compute all 5 gate indicators from ordered candles or fail closed with None."""
    if len(candles) < MIN_CANDLES_FOR_INDICATORS:
        return None

    high = pd.Series([c.high for c in candles], dtype="float64")
    low = pd.Series([c.low for c in candles], dtype="float64")
    close = pd.Series([c.close for c in candles], dtype="float64")
    volume = pd.Series([c.volume for c in candles], dtype="float64")

    if not all(bool(s.map(math.isfinite).all()) for s in (high, low, close, volume)):
        logger.warning("indicators_non_finite_input", count=len(candles))
        return None

    try:
        adx = float(ADXIndicator(high=high, low=low, close=close, window=ADX_PERIOD).adx().iloc[-1])
        atr_series = AverageTrueRange(
            high=high,
            low=low,
            close=close,
            window=ATR_PERIOD,
        ).average_true_range()
        atr_latest = float(atr_series.iloc[-1])
        atr_ma_50 = float(atr_series.rolling(ATR_MA_PERIOD).mean().iloc[-1])
        choppiness = _compute_choppiness(high, low, close)
        avg_vol_20 = float(volume.iloc[-RVOL_PERIOD:].mean())
        bb = BollingerBands(close=close, window=BB_PERIOD, window_dev=BB_STD)
        bb_high = float(bb.bollinger_hband().iloc[-1])
        bb_low = float(bb.bollinger_lband().iloc[-1])
        bb_mid = float(bb.bollinger_mavg().iloc[-1])
    except Exception as exc:
        logger.warning("indicators_computation_error", error_type=type(exc).__name__)
        return None

    if choppiness is None or atr_ma_50 <= 0 or avg_vol_20 <= 0 or bb_mid <= 0:
        return None

    atr_ratio = atr_latest / atr_ma_50
    rvol = float(volume.iloc[-1]) / avg_vol_20
    # Fractional BB width matches strategy_*.yaml bb_width_min (e.g., 0.005 = 0.5%).
    bb_width = (bb_high - bb_low) / bb_mid

    result = {
        "adx": adx,
        "choppiness": choppiness,
        "atr": atr_latest,
        "atr_ma_50": atr_ma_50,
        "atr_ratio": atr_ratio,
        "rvol": rvol,
        "bb_width": bb_width,
    }
    if not all(math.isfinite(val) for val in result.values()):
        logger.warning("indicators_non_finite_output", count=len(candles))
        return None

    return result


def compute_regime_indicators(
    candles: Sequence[Candle],
    ema_period: int = EMA_PERIOD_DEFAULT,
) -> dict[str, float] | None:
    """Compute 10-bar EMA slope for regime direction; fail closed on invalid inputs."""
    required = max(MIN_CANDLES_FOR_INDICATORS, ema_period + EMA_SLOPE_LOOKBACK + 1)
    if len(candles) < required:
        return None

    close = pd.Series([c.close for c in candles], dtype="float64")
    if not bool(close.map(math.isfinite).all()):
        logger.warning("regime_indicators_non_finite_input", count=len(candles))
        return None

    try:
        ema = close.ewm(span=ema_period, adjust=False).mean()
        ema_prev = float(ema.iloc[-(EMA_SLOPE_LOOKBACK + 1)])
        ema_curr = float(ema.iloc[-1])
    except Exception as exc:
        logger.warning("regime_indicators_computation_error", error_type=type(exc).__name__)
        return None

    if not (math.isfinite(ema_prev) and math.isfinite(ema_curr)) or ema_prev <= 0:
        return None

    ema200_slope = (ema_curr - ema_prev) / ema_prev
    if not math.isfinite(ema200_slope):
        logger.warning("regime_indicators_non_finite_output", count=len(candles))
        return None

    return {"ema200_slope": ema200_slope}
