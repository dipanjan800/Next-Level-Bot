"""In-memory bounded candle buffer keyed by (symbol, timeframe) with same-ts upsert."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence

from shared.schemas.candle import Candle

__all__ = [
    "DEFAULT_BUFFER_MAXLEN",
    "CandleBuffer",
    "get_default_buffer",
]

DEFAULT_BUFFER_MAXLEN = 300


class CandleBuffer:
    """Bounded FIFO store holding recent OHLCV bars per (symbol, timeframe)."""

    def __init__(self, maxlen: int = DEFAULT_BUFFER_MAXLEN) -> None:
        """Initialize empty deque map with positive maximum bar retention."""
        if maxlen <= 0:
            raise ValueError("maxlen must be positive")
        self._maxlen = maxlen
        self._buffers: dict[tuple[str, str], deque[Candle]] = {}

    def add_candle(self, candle: Candle) -> None:
        """Upsert same-timestamp open bar, append newer bars, and ignore stale ticks."""
        key = (candle.symbol, candle.timeframe)
        dq = self._buffers.get(key)
        if dq is None:
            dq = deque(maxlen=self._maxlen)
            self._buffers[key] = dq

        if not dq:
            dq.append(candle)
            return

        latest_ts = dq[-1].ts_utc
        if candle.ts_utc == latest_ts:
            dq[-1] = candle
        elif candle.ts_utc > latest_ts:
            dq.append(candle)

    def add_candles(self, candles: Sequence[Candle]) -> None:
        """Add multiple candles sequentially (oldest-first recommended)."""
        for candle in candles:
            self.add_candle(candle)

    def get_candles(
        self,
        symbol: str,
        timeframe: str,
        limit: int | None = None,
        min_required: int = 0,
    ) -> list[Candle] | None:
        """Return recent candles or None if fewer than min_required bars exist."""
        dq = self._buffers.get((symbol, timeframe))
        if dq is None or len(dq) < min_required:
            return None

        items = list(dq)
        if limit is not None:
            if limit <= 0:
                return []
            return items[-limit:]
        return items

    def clear(self, symbol: str | None = None, timeframe: str | None = None) -> None:
        """Clear all buffers or a specific (symbol, timeframe) feed (for testing)."""
        if symbol is None and timeframe is None:
            self._buffers.clear()
            return
        if symbol is not None and timeframe is not None:
            self._buffers.pop((symbol, timeframe), None)
            return
        for key in list(self._buffers.keys()):
            if (symbol is None or key[0] == symbol) and (timeframe is None or key[1] == timeframe):
                del self._buffers[key]


_default_buffer: CandleBuffer = CandleBuffer()


def get_default_buffer() -> CandleBuffer:
    """Return the process-wide singleton CandleBuffer."""
    return _default_buffer
