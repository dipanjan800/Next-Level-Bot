"""pyvsmc liquidity sweep and unmitigated order-block confluence detector."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

import numpy as np
import numpy.typing as npt
import pyvsmc  # pyvsmc ships py.typed stubs

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from shared.schemas.aliases import Mode, SignalSide
from shared.schemas.candle import Candle
from shared.schemas.strategy_config import StructureConfig
from shared.schemas.structure import StructureState
from worker.gates.indicators import MIN_CANDLES_FOR_INDICATORS

__all__ = [
    "CONFLUENCE_WEIGHT_OB",
    "CONFLUENCE_WEIGHT_SWEEP",
    "CONFLUENCE_WEIGHT_ZONE",
    "SWEEP_RECENCY_BARS",
    "StructureNoConfluenceError",
    "detect_structure",
]

SWEEP_RECENCY_BARS = 5
CONFLUENCE_WEIGHT_SWEEP = 0.40
CONFLUENCE_WEIGHT_OB = 0.40
CONFLUENCE_WEIGHT_ZONE = 0.20

_EQUAL_THRESHOLD = 0.001
_SWING_WINDOW_SIZE = 2
_SCORE_PRECISION = 4

logger = get_logger(__name__)


class StructureNoConfluenceError(Exception):
    """Raised when every MTF-aligned symbol lacks sweep + unmitigated OB confluence."""

    def __init__(
        self,
        symbols: list[str] | None = None,
        reason_code: ReasonCode = ReasonCode.STRUCTURE_NO_CONFLUENCE,
    ) -> None:
        self.reason_code = reason_code
        self.symbols = symbols or []
        super().__init__(reason_code.value)


def _no_confluence(
    symbol: str,
    mode: Mode,
    ts_utc: datetime,
    *,
    sweep_type: Literal["bullish", "bearish"] | None = None,
    sweep_level: float | None = None,
    ob_zone_high: float | None = None,
    ob_zone_low: float | None = None,
    confluence_score: float = 0.0,
) -> StructureState:
    """Build a fail-closed NONE StructureState with STRUCTURE_NO_CONFLUENCE."""
    safe_sweep = sweep_level if (sweep_level is not None and sweep_level >= 0) else None
    safe_high = ob_zone_high if (ob_zone_high is not None and ob_zone_high >= 0) else None
    safe_low = ob_zone_low if (ob_zone_low is not None and ob_zone_low >= 0) else None
    if safe_high is not None and safe_low is not None and safe_low >= safe_high:
        safe_high = None
        safe_low = None
    return StructureState(
        symbol=symbol,
        mode=mode,
        signal="NONE",
        sweep_type=sweep_type,
        sweep_level=safe_sweep,
        ob_zone_high=safe_high,
        ob_zone_low=safe_low,
        confluence_score=max(0.0, min(1.0, round(confluence_score, _SCORE_PRECISION))),
        reason_code=ReasonCode.STRUCTURE_NO_CONFLUENCE,
        ts_utc=ts_utc,
    )


def _find_recent_confirmed_sweep(
    sweep_low: npt.NDArray[np.bool_],
    sweep_high: npt.NDArray[np.bool_],
    sweep_level: npt.NDArray[np.float64],
    last_close: float,
) -> tuple[Literal["bullish", "bearish"], float] | None:
    """Return most recent confirmed sweep within SWEEP_RECENCY_BARS if close still respects it."""
    n = int(sweep_low.shape[0])
    start_idx = max(0, n - SWEEP_RECENCY_BARS)
    for idx in range(n - 1, start_idx - 1, -1):
        level = float(sweep_level[idx])
        if not math.isfinite(level) or level < 0:
            continue
        is_bull = bool(sweep_low[idx]) and last_close > level
        is_bear = bool(sweep_high[idx]) and last_close < level
        if is_bull and not is_bear:
            return ("bullish", level)
        if is_bear and not is_bull:
            return ("bearish", level)
    return None


def detect_structure(
    symbol: str,
    mode: Mode,
    candles: Sequence[Candle],
    cfg: StructureConfig,
) -> StructureState:
    """Detect confirmed liquidity sweep + unmitigated OB confluence using pyvsmc."""
    fallback_ts = candles[-1].ts_utc if candles else datetime.now(UTC)
    if len(candles) < MIN_CANDLES_FOR_INDICATORS:
        return _no_confluence(symbol, mode, fallback_ts)

    open_arr = np.asarray([c.open for c in candles], dtype=np.float64)
    high_arr = np.asarray([c.high for c in candles], dtype=np.float64)
    low_arr = np.asarray([c.low for c in candles], dtype=np.float64)
    close_arr = np.asarray([c.close for c in candles], dtype=np.float64)

    arrays = (open_arr, high_arr, low_arr, close_arr)
    if not all(bool(np.isfinite(arr).all()) for arr in arrays):
        logger.warning("structure_non_finite_input", symbol=symbol, count=len(candles))
        return _no_confluence(symbol, mode, fallback_ts)

    liq = pyvsmc.detect_liquidity(
        high_arr,
        low_arr,
        close_arr,
        equal_threshold=_EQUAL_THRESHOLD,
        sweep_lookback=cfg.sweep_lookback,
        window_size=_SWING_WINDOW_SIZE,
    )
    obs = pyvsmc.detect_order_blocks(
        open_arr,
        high_arr,
        low_arr,
        close_arr,
        lookback=cfg.ob_lookback,
        zone_mode=cfg.zone_mode,
        compute_mitigation=True,
        use_fvg=True,
        use_bos=True,
        window_size=_SWING_WINDOW_SIZE,
    )

    last_close = float(close_arr[-1])
    last_low = float(low_arr[-1])
    last_high = float(high_arr[-1])

    sweep = _find_recent_confirmed_sweep(
        liq.sweep_low,
        liq.sweep_high,
        liq.sweep_level,
        last_close,
    )
    if sweep is None:
        return _no_confluence(symbol, mode, fallback_ts)

    sweep_type, sweep_lvl = sweep
    ob_direction_mask = obs.bullish_ob if sweep_type == "bullish" else obs.bearish_ob
    # Doji guard (ob_low < ob_high) enforced strictly before selecting an OB anchor.
    valid_ob_mask = (
        ob_direction_mask
        & ~obs.mitigated
        & ~obs.is_breaker
        & (obs.validated_index != -1)
        & np.isfinite(obs.ob_high)
        & np.isfinite(obs.ob_low)
        & (obs.ob_low < obs.ob_high)
    )
    valid_indices = np.where(valid_ob_mask)[0]
    if valid_indices.size == 0:
        return _no_confluence(
            symbol,
            mode,
            fallback_ts,
            sweep_type=sweep_type,
            sweep_level=sweep_lvl,
            confluence_score=CONFLUENCE_WEIGHT_SWEEP,
        )

    ob_idx = int(valid_indices[-1])
    ob_high_val = float(obs.ob_high[ob_idx])
    ob_low_val = float(obs.ob_low[ob_idx])

    score = CONFLUENCE_WEIGHT_SWEEP + CONFLUENCE_WEIGHT_OB
    price_in_zone = (ob_low_val <= last_close <= ob_high_val) or (
        last_low <= ob_high_val and last_high >= ob_low_val
    )
    if price_in_zone:
        score += CONFLUENCE_WEIGHT_ZONE

    rounded_score = round(score, _SCORE_PRECISION)
    if rounded_score < cfg.confluence_min_score:
        return _no_confluence(
            symbol,
            mode,
            fallback_ts,
            sweep_type=sweep_type,
            sweep_level=sweep_lvl,
            ob_zone_high=ob_high_val,
            ob_zone_low=ob_low_val,
            confluence_score=rounded_score,
        )

    signal: SignalSide = "LONG" if sweep_type == "bullish" else "SHORT"
    return StructureState(
        symbol=symbol,
        mode=mode,
        signal=signal,
        sweep_type=sweep_type,
        sweep_level=sweep_lvl,
        ob_zone_high=ob_high_val,
        ob_zone_low=ob_low_val,
        confluence_score=rounded_score,
        reason_code=None,
        ts_utc=fallback_ts,
    )
