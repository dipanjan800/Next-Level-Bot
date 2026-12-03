"""Shared type aliases for schema contracts.

NOT reason codes (see shared/constants).
"""

from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import AfterValidator

__all__ = [
    "AdvisoryDecision",
    "HaltStateName",
    "LLMProvider",
    "Mode",
    "RegimeType",
    "SignalSide",
    "UtcDatetime",
    "ensure_utc_datetime",
]

Mode = Literal["scalping", "intraday", "swing"]
RegimeType = Literal["TRENDING", "RANGING", "HIGH_VOLATILITY", "NO_TRADE_ZONE"]
SignalSide = Literal["LONG", "SHORT", "NONE"]
HaltStateName = Literal["NORMAL", "HALTED_AUTO", "HALTED_MANUAL", "RECOVERING"]
AdvisoryDecision = Literal["TRADE", "NO_TRADE", "VETO"]
LLMProvider = Literal["openrouter", "ollama", "deterministic_template"]


def ensure_utc_datetime(value: datetime) -> datetime:
    """Reject naive or non-UTC datetimes under mypy --strict without a Pydantic mypy plugin."""
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("datetime must be timezone-aware UTC (offset == 0)")
    return value


UtcDatetime = Annotated[datetime, AfterValidator(ensure_utc_datetime)]
