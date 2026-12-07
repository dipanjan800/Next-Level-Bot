"""Unit tests for worker.data.candle_buffer and worker.gates.indicators."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from ta.trend import ADXIndicator  # type: ignore[import-untyped]
from ta.volatility import AverageTrueRange  # type: ignore[import-untyped]

from shared.schemas.candle import Candle
from worker.data.candle_buffer import DEFAULT_BUFFER_MAXLEN, CandleBuffer
from worker.gates.indicators import MIN_CANDLES_FOR_INDICATORS, compute_indicators


def _make_bar(
    idx: int,
    *,
    symbol: str = "ETHUSD",
    timeframe: str = "5m",
    open_px: float = 100.0,
    high_px: float = 101.0,
    low_px: float = 99.0,
    close_px: float = 100.5,
    volume: float = 100.0,
    ts_utc: datetime | None = None,
) -> Candle:
    """Build an immutable UTC Candle fixture."""
    base_ts = datetime(2026, 12, 5, 0, 0, tzinfo=UTC)
    return Candle(
        symbol=symbol,
        timeframe=timeframe,
        ts_utc=ts_utc if ts_utc is not None else base_ts + timedelta(minutes=5 * idx),
        open=open_px,
        high=high_px,
        low=low_px,
        close=close_px,
        volume=volume,
    )


def _make_trending_candles(count: int = 120) -> list[Candle]:
    """Generate a steady uptrend series for ADX/CHOP/ATR testing."""
    candles: list[Candle] = []
    for idx in range(count):
        base = 100.0 + idx * 1.5
        candles.append(
            _make_bar(
                idx,
                open_px=base,
                high_px=base + 1.2,
                low_px=base - 0.3,
                close_px=base + 1.0,
                volume=100.0 + (idx % 5) * 10.0,
            )
        )
    return candles


def test_candle_buffer_stores_last_n_candles() -> None:
    """Buffer retains at most maxlen=300 bars and slices limit cleanly."""
    buf = CandleBuffer()
    for idx in range(350):
        buf.add_candle(_make_bar(idx))

    all_bars = buf.get_candles("ETHUSD", "5m")
    assert all_bars is not None
    assert len(all_bars) == DEFAULT_BUFFER_MAXLEN
    assert all_bars[0].ts_utc == _make_bar(50).ts_utc
    assert all_bars[-1].ts_utc == _make_bar(349).ts_utc

    last_50 = buf.get_candles("ETHUSD", "5m", limit=50)
    assert last_50 is not None
    assert len(last_50) == 50
    assert last_50[0].ts_utc == _make_bar(300).ts_utc


def test_candle_buffer_same_ts_upserts() -> None:
    """Identical ts_utc updates latest bar in-place; older ts_utc is ignored."""
    buf = CandleBuffer()
    ts0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    first = _make_bar(0, ts_utc=ts0, close_px=100.0, volume=50.0)
    updated = _make_bar(0, ts_utc=ts0, close_px=101.5, volume=75.0)
    older = _make_bar(0, ts_utc=ts0 - timedelta(minutes=5), close_px=99.0, volume=10.0)

    buf.add_candle(first)
    buf.add_candle(updated)
    buf.add_candle(older)

    bars = buf.get_candles("ETHUSD", "5m")
    assert bars is not None
    assert len(bars) == 1
    assert bars[0].close == 101.5
    assert bars[0].volume == 75.0


def test_candle_buffer_returns_none_if_insufficient() -> None:
    """Buffer returns None when empty or below min_required warmup count."""
    buf = CandleBuffer()
    assert buf.get_candles("ETHUSD", "5m", min_required=1) is None

    buf.add_candles([_make_bar(idx) for idx in range(50)])
    assert buf.get_candles("ETHUSD", "5m", min_required=MIN_CANDLES_FOR_INDICATORS) is None
    assert buf.get_candles("ETHUSD", "5m", min_required=50) is not None


def test_adx_calculation_matches_reference() -> None:
    """ADX matches ta.trend.ADXIndicator and reflects strong directional trend."""
    candles = _make_trending_candles(120)
    result = compute_indicators(candles)
    assert result is not None

    ref_adx = float(
        ADXIndicator(
            high=pd.Series([c.high for c in candles]),
            low=pd.Series([c.low for c in candles]),
            close=pd.Series([c.close for c in candles]),
            window=14,
        )
        .adx()
        .iloc[-1]
    )
    assert result["adx"] == pytest.approx(ref_adx, rel=1e-9)
    assert result["adx"] > 25.0


def test_atr_ratio_calculation() -> None:
    """ATR ratio matches atr_latest / rolling_mean_50(atr) and reacts to volatility rise."""
    candles: list[Candle] = []
    for idx in range(120):
        spread = 0.5 if idx < 100 else 3.0
        candles.append(
            _make_bar(
                idx,
                open_px=100.0,
                high_px=100.0 + spread,
                low_px=100.0 - spread,
                close_px=100.2,
            )
        )

    result = compute_indicators(candles)
    assert result is not None

    atr_series = AverageTrueRange(
        high=pd.Series([c.high for c in candles]),
        low=pd.Series([c.low for c in candles]),
        close=pd.Series([c.close for c in candles]),
        window=14,
    ).average_true_range()
    expected_ratio = float(atr_series.iloc[-1]) / float(atr_series.rolling(50).mean().iloc[-1])
    assert result["atr_ratio"] == pytest.approx(expected_ratio, rel=1e-9)
    assert result["atr_ratio"] > 1.0


def test_choppiness_calculation() -> None:
    """Flat 14-bar zero range returns None fail-closed; trend yields low choppiness."""
    trending = _make_trending_candles(120)
    trend_res = compute_indicators(trending)
    assert trend_res is not None
    assert 0.0 < trend_res["choppiness"] < 38.2

    flat_tail = _make_trending_candles(105)
    for idx in range(105, 120):
        flat_tail.append(_make_bar(idx, open_px=260.0, high_px=260.0, low_px=260.0, close_px=260.0))
    assert compute_indicators(flat_tail) is None


def test_bb_width_is_fractional_not_percentage() -> None:
    """Bollinger band width is fractional (~0.005 for 0.5% spread), never ~0.5 percentage."""
    candles: list[Candle] = []
    for idx in range(120):
        # Last 20 bars alternate 100.125 and 99.875 -> mean=100.0, std=0.125 -> (h-l)/m=0.005.
        close_px = 100.125 if idx % 2 == 0 else 99.875
        candles.append(
            _make_bar(
                idx,
                open_px=100.0,
                high_px=close_px + 0.05,
                low_px=close_px - 0.05,
                close_px=close_px,
                volume=100.0,
            )
        )

    result = compute_indicators(candles)
    assert result is not None
    assert result["bb_width"] == pytest.approx(0.005, abs=1e-6)
    assert result["bb_width"] < 0.01


def test_rvol_calculation() -> None:
    """RVOL equals latest volume divided by 20-period mean volume."""
    candles = _make_trending_candles(119)
    for idx, bar in enumerate(candles):
        candles[idx] = bar.model_copy(update={"volume": 100.0})
    candles.append(
        _make_bar(
            119,
            open_px=278.5,
            high_px=279.7,
            low_px=278.2,
            close_px=279.5,
            volume=250.0,
        )
    )

    result = compute_indicators(candles)
    assert result is not None
    expected_avg = (19 * 100.0 + 250.0) / 20.0
    assert result["rvol"] == pytest.approx(250.0 / expected_avg, rel=1e-9)


def test_compute_indicators_returns_none_on_nan() -> None:
    """Insufficient history, zero volume average, and NaN OHLC fail closed returning None."""
    assert compute_indicators(_make_trending_candles(MIN_CANDLES_FOR_INDICATORS - 1)) is None

    nan_series = _make_trending_candles(120)
    nan_series[-1] = Candle.model_construct(
        symbol="ETHUSD",
        timeframe="5m",
        ts_utc=nan_series[-1].ts_utc,
        open=100.0,
        high=101.0,
        low=99.0,
        close=float("nan"),
        volume=100.0,
    )
    assert compute_indicators(nan_series) is None

    zero_vol = _make_trending_candles(120)
    for idx in range(100, 120):
        zero_vol[idx] = zero_vol[idx].model_copy(update={"volume": 0.0})
    assert compute_indicators(zero_vol) is None
    assert math.isfinite(1.0)
