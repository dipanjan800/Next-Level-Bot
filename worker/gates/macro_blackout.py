"""Macro-event blackout gate (+/- 30 minutes around CPI, FOMC, and NFP)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from shared.schemas.aliases import UtcDatetime

__all__ = [
    "BLACKOUT_WINDOW_SEC",
    "DEFAULT_CALENDAR_PATH",
    "HIGH_IMPACT_EVENTS",
    "MacroBlackoutError",
    "MacroCalendar",
    "MacroEvent",
    "check_macro_blackout",
    "find_active_blackout_event",
]

BLACKOUT_WINDOW_SEC = 1800
HIGH_IMPACT_EVENTS: frozenset[str] = frozenset({"CPI", "FOMC", "NFP"})
_EVENT_KEYWORD_PATTERN = re.compile(r"\b(CPI|FOMC|NFP)\b", re.IGNORECASE)
DEFAULT_CALENDAR_PATH = (
    Path(__file__).resolve().parent.parent.parent / "config" / "macro_calendar.json"
)

_CACHE: dict[tuple[Path, int], MacroCalendar] = {}

logger = get_logger(__name__)


class MacroEvent(BaseModel):
    """Single scheduled macro announcement entry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    date_utc: UtcDatetime
    impact: Literal["high", "medium", "low"]


class MacroCalendar(BaseModel):
    """Static macro calendar schema (ignores informational top-level keys like _comment)."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    events: list[MacroEvent]


class MacroBlackoutError(Exception):
    """Raised fail-closed when inside a macro blackout window or calendar is invalid."""

    def __init__(self, event_name: str) -> None:
        """Store triggering event name and canonical MACRO_BLACKOUT reason code."""
        self.event_name = event_name
        self.reason_code = ReasonCode.MACRO_BLACKOUT
        super().__init__(f"Macro blackout active: {event_name}")


def _load_calendar(path: Path) -> MacroCalendar | None:
    """Load and validate macro calendar JSON with mtime_ns caching; fail-closed on errors."""
    resolved = path.resolve()
    try:
        mtime_ns = resolved.stat().st_mtime_ns
    except OSError as exc:
        logger.warning(
            "macro_calendar_unavailable",
            reason_code=ReasonCode.MACRO_BLACKOUT.value,
            error_type=type(exc).__name__,
        )
        return None

    cache_key = (resolved, mtime_ns)
    cached = _CACHE.get(cache_key)
    if cached is not None:
        return cached

    try:
        raw_text = resolved.read_text(encoding="utf-8")
        raw_data = json.loads(raw_text)
        calendar = MacroCalendar.model_validate(raw_data)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
        logger.warning(
            "macro_calendar_unavailable",
            reason_code=ReasonCode.MACRO_BLACKOUT.value,
            error_type=type(exc).__name__,
        )
        return None

    _CACHE[cache_key] = calendar
    return calendar


def _is_tracked_high_impact(event: MacroEvent) -> bool:
    """Return True if event has high impact and matches CPI, FOMC, or NFP."""
    if event.impact != "high":
        return False
    match = _EVENT_KEYWORD_PATTERN.search(event.name)
    if match is None:
        return False
    return match.group(1).upper() in HIGH_IMPACT_EVENTS


def find_active_blackout_event(
    now_utc: datetime | None = None,
    calendar_path: Path | None = None,
) -> MacroEvent | None:
    """Return the active MacroEvent inside +/-30m window, or fail closed on bad config."""
    target_path = calendar_path if calendar_path is not None else DEFAULT_CALENDAR_PATH
    calendar = _load_calendar(target_path)
    if calendar is None:
        raise MacroBlackoutError("config_missing_or_invalid")

    current_time = now_utc if now_utc is not None else datetime.now(UTC)
    for event in calendar.events:
        if not _is_tracked_high_impact(event):
            continue
        if abs((current_time - event.date_utc).total_seconds()) <= BLACKOUT_WINDOW_SEC:
            return event

    return None


def check_macro_blackout(
    now_utc: datetime | None = None,
    calendar_path: Path | None = None,
) -> ReasonCode | None:
    """Return ReasonCode.MACRO_BLACKOUT if active or config invalid, else None."""
    try:
        event = find_active_blackout_event(now_utc=now_utc, calendar_path=calendar_path)
    except MacroBlackoutError:
        return ReasonCode.MACRO_BLACKOUT
    return ReasonCode.MACRO_BLACKOUT if event is not None else None
