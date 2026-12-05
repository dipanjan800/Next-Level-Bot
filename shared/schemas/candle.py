"""Immutable internal OHLCV Candle contract shared across data and strategy layers."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from shared.schemas.aliases import UtcDatetime

__all__ = ["Candle"]


class Candle(BaseModel):
    """Validated UTC OHLCV candlestick bar parsed from market feeds."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    symbol: str = Field(min_length=1, max_length=20)
    timeframe: str = Field(pattern=r"^[0-9]+[mhd]$")
    ts_utc: UtcDatetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: float = Field(ge=0)
