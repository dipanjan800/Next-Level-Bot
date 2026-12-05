"""Mocked unit tests for worker.gates.macro_blackout and cycle.py integration."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from worker.cycle import run_cycle
from worker.gates.macro_blackout import (
    BLACKOUT_WINDOW_SEC,
    MacroEvent,
    check_macro_blackout,
    find_active_blackout_event,
)


def _write_calendar(tmp_path: Path, events: list[dict[str, object]]) -> Path:
    """Write a temporary macro calendar JSON fixture."""
    path = tmp_path / "macro_calendar.json"
    path.write_text(
        json.dumps({"_comment": "test fixture", "events": events}),
        encoding="utf-8",
    )
    return path


def test_macro_blackout_returns_none_when_no_events(tmp_path: Path) -> None:
    """Empty calendar and far-future events return None without blackouts."""
    empty_path = _write_calendar(tmp_path, [])
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    assert check_macro_blackout(now_utc=now, calendar_path=empty_path) is None

    future_path = tmp_path / "future.json"
    future_path.write_text(
        json.dumps(
            {
                "events": [
                    {
                        "name": "US CPI",
                        "date_utc": "2026-12-20T13:30:00Z",
                        "impact": "high",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    assert check_macro_blackout(now_utc=now, calendar_path=future_path) is None


def test_macro_blackout_detects_event_within_30_min(tmp_path: Path) -> None:
    """Detects CPI/FOMC/NFP within +/-1800s and allows 1801s outside the window."""
    event_time = datetime(2026, 12, 15, 13, 30, tzinfo=UTC)
    cal_path = _write_calendar(
        tmp_path,
        [
            {
                "name": "US CPI",
                "date_utc": event_time.isoformat().replace("+00:00", "Z"),
                "impact": "high",
            }
        ],
    )

    assert (
        check_macro_blackout(
            now_utc=event_time - timedelta(seconds=BLACKOUT_WINDOW_SEC),
            calendar_path=cal_path,
        )
        is ReasonCode.MACRO_BLACKOUT
    )
    assert (
        check_macro_blackout(now_utc=event_time, calendar_path=cal_path)
        is ReasonCode.MACRO_BLACKOUT
    )
    assert (
        check_macro_blackout(
            now_utc=event_time + timedelta(seconds=BLACKOUT_WINDOW_SEC),
            calendar_path=cal_path,
        )
        is ReasonCode.MACRO_BLACKOUT
    )
    assert (
        check_macro_blackout(
            now_utc=event_time + timedelta(seconds=BLACKOUT_WINDOW_SEC + 1),
            calendar_path=cal_path,
        )
        is None
    )


def test_macro_blackout_ignores_low_impact_events(tmp_path: Path) -> None:
    """Low/medium impact or untracked high-impact event names do not trigger blackout."""
    event_time = datetime(2026, 12, 15, 13, 30, tzinfo=UTC)
    cal_path = _write_calendar(
        tmp_path,
        [
            {"name": "US CPI", "date_utc": "2026-12-15T13:30:00Z", "impact": "low"},
            {"name": "FOMC Minutes", "date_utc": "2026-12-15T13:30:00Z", "impact": "medium"},
            {"name": "US GDP Preliminary", "date_utc": "2026-12-15T13:30:00Z", "impact": "high"},
            {"name": "CPIISH Index", "date_utc": "2026-12-15T13:30:00Z", "impact": "high"},
        ],
    )

    assert find_active_blackout_event(now_utc=event_time, calendar_path=cal_path) is None
    assert check_macro_blackout(now_utc=event_time, calendar_path=cal_path) is None


def test_macro_blackout_fails_closed_on_missing_config(tmp_path: Path) -> None:
    """Missing calendar file fails closed with MACRO_BLACKOUT."""
    missing_path = tmp_path / "does_not_exist.json"
    assert check_macro_blackout(calendar_path=missing_path) is ReasonCode.MACRO_BLACKOUT


def test_macro_blackout_fails_closed_on_invalid_json(tmp_path: Path) -> None:
    """Malformed JSON or naive datetime fails closed with MACRO_BLACKOUT."""
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    assert check_macro_blackout(calendar_path=bad_json) is ReasonCode.MACRO_BLACKOUT

    naive_dt = tmp_path / "naive.json"
    naive_dt.write_text(
        json.dumps(
            {
                "events": [
                    {
                        "name": "US NFP",
                        "date_utc": "2026-12-15T13:30:00",
                        "impact": "high",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    assert check_macro_blackout(calendar_path=naive_dt) is ReasonCode.MACRO_BLACKOUT


async def test_cycle_aborts_on_macro_blackout() -> None:
    """Active macro blackout aborts run_cycle immediately with MACRO_BLACKOUT."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    active_event = MacroEvent(
        name="FOMC Rate Decision",
        date_utc=datetime(2026, 12, 16, 19, 0, tzinfo=UTC),
        impact="high",
    )
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})

    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch("worker.cycle.find_active_blackout_event", return_value=active_event),
    ):
        await run_cycle("intraday")

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    stages = [entry["stage"] for entry in logs if entry.get("event") == "cycle_stage"]
    aborts = [entry for entry in logs if entry.get("event") == "cycle_aborted"]

    assert stages == ["halt_check"]
    assert len(aborts) == 1
    assert aborts[0]["level"] == "warning"
    assert aborts[0]["outcome"] == "ABORT"
    assert aborts[0]["reason_code"] == ReasonCode.MACRO_BLACKOUT.value
    assert aborts[0]["event_name"] == "FOMC Rate Decision"
    assert not any(entry.get("event") == "cycle_complete" for entry in logs)
