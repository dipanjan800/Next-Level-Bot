"""Deterministic pre-indicator data quality gate (DATA_STALE, DATA_MALFORMED)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime

from shared.constants.reason_codes import ReasonCode
from shared.schemas.candle import Candle
from shared.utils import timeframe_to_seconds

__all__ = [
    "STALE_TIMEFRAME_MULTIPLIER",
    "DataQualityError",
    "check_data_quality",
]

STALE_TIMEFRAME_MULTIPLIER = 2


class DataQualityError(Exception):
    """Raised when candle freshness or OHLCV integrity fails closed."""

    def __init__(self, reason_code: ReasonCode) -> None:
        """Store canonical reason code and descriptive error message."""
        self.reason_code = reason_code
        super().__init__(f"Data quality check failed: {reason_code}")


def check_data_quality(
    candles: Sequence[Candle],
    timeframe: str,
    now_utc: datetime | None = None,
) -> ReasonCode | None:
    """Validate latest candle freshness and OHLCV integrity, returning abort code or None."""
    if not candles:
        return ReasonCode.DATA_STALE

    latest = candles[-1]
    current_time = now_utc if now_utc is not None else datetime.now(UTC)
    tf_sec = timeframe_to_seconds(timeframe)
    age_sec = (current_time - latest.ts_utc).total_seconds()
    if age_sec > STALE_TIMEFRAME_MULTIPLIER * tf_sec:
        return ReasonCode.DATA_STALE

    values = (latest.open, latest.high, latest.low, latest.close, latest.volume)
    if not all(math.isfinite(val) for val in values):
        return ReasonCode.DATA_MALFORMED

    if latest.high < latest.low:
        return ReasonCode.DATA_MALFORMED

    if latest.close > latest.high or latest.close < latest.low:
        return ReasonCode.DATA_MALFORMED

    if latest.open > latest.high or latest.open < latest.low:
        return ReasonCode.DATA_MALFORMED

    if latest.volume <= 0:
        return ReasonCode.DATA_MALFORMED

    return None
