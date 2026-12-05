"""Shared utility helpers used across worker and shared modules."""

from __future__ import annotations

import re

__all__ = ["TIMEFRAME_UNIT_SECONDS", "timeframe_to_seconds"]

TIMEFRAME_UNIT_SECONDS: dict[str, int] = {
    "m": 60,
    "h": 3600,
    "d": 86400,
}

_TIMEFRAME_PATTERN = re.compile(r"^([1-9][0-9]*)([mhd])$")


def timeframe_to_seconds(timeframe: str) -> int:
    """Convert a candlestick timeframe string (e.g., 1m, 15m, 1h) to seconds."""
    match = _TIMEFRAME_PATTERN.fullmatch(timeframe.strip())
    if match is None:
        raise ValueError(f"invalid timeframe: {timeframe!r}")
    count = int(match.group(1))
    unit = match.group(2)
    return count * TIMEFRAME_UNIT_SECONDS[unit]
