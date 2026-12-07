"""Shared test helpers and synthetic structure candle fixtures for worker tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from shared.schemas.aliases import Mode
from shared.schemas.candle import Candle
from shared.schemas.structure import StructureState

__all__ = [
    "make_long_structure",
    "make_short_structure",
    "make_synthetic_candles_sweep_ob",
]


def make_long_structure(
    symbol: str = "ETHUSD",
    mode: Mode = "scalping",
    *,
    ts_utc: datetime | None = None,
) -> StructureState:
    """Build a valid LONG StructureState matching Pydantic schema constraints."""
    return StructureState(
        symbol=symbol,
        mode=mode,
        signal="LONG",
        sweep_type="bullish",
        sweep_level=3000.0,
        ob_zone_high=3010.0,
        ob_zone_low=2995.0,
        confluence_score=0.85,
        reason_code=None,
        ts_utc=ts_utc or datetime.now(UTC),
    )


def make_short_structure(
    symbol: str = "ETHUSD",
    mode: Mode = "scalping",
    *,
    ts_utc: datetime | None = None,
) -> StructureState:
    """Build a valid SHORT StructureState matching Pydantic schema constraints."""
    return StructureState(
        symbol=symbol,
        mode=mode,
        signal="SHORT",
        sweep_type="bearish",
        sweep_level=3100.0,
        ob_zone_high=3115.0,
        ob_zone_low=3090.0,
        confluence_score=0.85,
        reason_code=None,
        ts_utc=ts_utc or datetime.now(UTC),
    )


def make_synthetic_candles_sweep_ob(
    direction: str = "bullish",
    n: int = 150,
    *,
    symbol: str = "ETHUSD",
    timeframe: str = "5m",
) -> list[Candle]:
    """Generate deterministic candles with an unmitigated OB and a final-bar sweep."""
    if n < 120:
        raise ValueError("n must be >= 120 to accommodate indicator warmup and structure window")

    start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    candles: list[Candle] = []

    def _append(idx: int, op: float, hi: float, lo: float, cl: float, vol: float = 100.0) -> None:
        candles.append(
            Candle(
                symbol=symbol,
                timeframe=timeframe,
                ts_utc=start + timedelta(minutes=5 * idx),
                open=op,
                high=hi,
                low=lo,
                close=cl,
                volume=vol,
            )
        )

    if direction == "bullish":
        for idx in range(n - 25):
            _append(idx, 100.0, 101.0, 99.5, 100.2)
        # Bearish OB anchor -> FVG expansion -> higher consolidation -> SSL sweep below 104.5.
        _append(n - 25, 100.5, 101.0, 99.0, 99.5, vol=150.0)
        _append(n - 24, 99.5, 104.5, 99.5, 104.0, vol=180.0)
        _append(n - 23, 104.0, 108.0, 103.0, 107.5, vol=180.0)
        for idx in range(n - 22, n - 1):
            _append(idx, 105.0, 106.5, 104.5, 105.5)
        _append(n - 1, 105.0, 106.2, 103.5, 105.8, vol=140.0)
        return candles

    if direction == "bearish":
        for idx in range(n - 25):
            _append(idx, 100.0, 101.0, 99.0, 100.0)
        # Bullish OB anchor -> FVG drop -> lower consolidation -> BSL sweep above 96.0.
        _append(n - 25, 99.5, 102.0, 99.2, 101.5, vol=150.0)
        _append(n - 24, 101.5, 101.5, 96.0, 96.5, vol=180.0)
        _append(n - 23, 96.5, 98.0, 93.0, 94.0, vol=180.0)
        for idx in range(n - 22, n - 1):
            _append(idx, 95.0, 96.0, 94.0, 94.5)
        _append(n - 1, 95.0, 97.0, 94.5, 94.8, vol=140.0)
        return candles

    raise ValueError(f"Unsupported direction: {direction}")
