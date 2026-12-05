"""Mocked unit tests for worker.gates.data_quality and cycle.py integration."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.candle import Candle
from worker.cycle import _stage_data, run_cycle
from worker.gates.data_quality import DataQualityError, check_data_quality


def _make_candle(
    *,
    ts_utc: datetime | None = None,
    timeframe: str = "5m",
    open_px: float = 3000.0,
    high_px: float = 3010.0,
    low_px: float = 2990.0,
    close_px: float = 3005.0,
    volume: float = 120.0,
) -> Candle:
    """Create a Candle test fixture bypassing Pydantic checks when testing invalid OHLC."""
    return Candle.model_construct(
        symbol="ETHUSD",
        timeframe=timeframe,
        ts_utc=ts_utc or datetime(2026, 12, 5, 12, 0, tzinfo=UTC),
        open=open_px,
        high=high_px,
        low=low_px,
        close=close_px,
        volume=volume,
    )


def test_data_quality_passes_valid_candles() -> None:
    """Fresh, well-formed candles pass quality checks with None."""
    now = datetime(2026, 12, 5, 12, 5, tzinfo=UTC)
    candles = [_make_candle(ts_utc=now - timedelta(minutes=3), timeframe="5m")]

    assert check_data_quality(candles, "5m", now_utc=now) is None


def test_data_quality_returns_stale_for_empty_list() -> None:
    """Empty candle sequence fails closed with DATA_STALE."""
    assert check_data_quality([], "5m") is ReasonCode.DATA_STALE


def test_data_quality_returns_stale_for_old_candle() -> None:
    """Candle older than 2x timeframe returns DATA_STALE."""
    now = datetime(2026, 12, 5, 12, 30, tzinfo=UTC)
    # 5m -> threshold is 10m; 11m old triggers DATA_STALE.
    stale_candle = _make_candle(ts_utc=now - timedelta(minutes=11), timeframe="5m")

    assert check_data_quality([stale_candle], "5m", now_utc=now) is ReasonCode.DATA_STALE


@pytest.mark.parametrize(
    ("open_px", "high_px", "low_px", "close_px"),
    [
        (3000.0, 2980.0, 2990.0, 2985.0),  # high < low
        (3000.0, 3010.0, 2990.0, 3020.0),  # close > high
        (3000.0, 3010.0, 2990.0, 2980.0),  # close < low
        (3025.0, 3010.0, 2990.0, 3005.0),  # open > high
        (2975.0, 3010.0, 2990.0, 3005.0),  # open < low
        (3000.0, float("nan"), 2990.0, 3005.0),  # non-finite high
    ],
)
def test_data_quality_returns_malformed_for_invalid_ohlc(
    open_px: float,
    high_px: float,
    low_px: float,
    close_px: float,
) -> None:
    """Inconsistent or non-finite OHLC values return DATA_MALFORMED."""
    now = datetime(2026, 12, 5, 12, 5, tzinfo=UTC)
    bad = _make_candle(
        ts_utc=now - timedelta(seconds=30),
        open_px=open_px,
        high_px=high_px,
        low_px=low_px,
        close_px=close_px,
    )

    assert check_data_quality([bad], "5m", now_utc=now) is ReasonCode.DATA_MALFORMED


def test_data_quality_returns_malformed_for_zero_volume() -> None:
    """Zero-volume candle returns DATA_MALFORMED."""
    now = datetime(2026, 12, 5, 12, 5, tzinfo=UTC)
    zero_vol = _make_candle(ts_utc=now - timedelta(seconds=30), volume=0.0)

    assert check_data_quality([zero_vol], "5m", now_utc=now) is ReasonCode.DATA_MALFORMED


async def test_cycle_aborts_on_data_quality_failure() -> None:
    """Stale/malformed candles raise DataQualityError in _stage_data and abort run_cycle."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    stale_time = datetime.now(UTC) - timedelta(hours=2)
    stale_candle = _make_candle(ts_utc=stale_time, timeframe="5m")
    malformed_candle = _make_candle(ts_utc=datetime.now(UTC), timeframe="5m", volume=0.0)

    with (
        patch("worker.cycle._get_stage_candles", return_value=[stale_candle]),
        pytest.raises(DataQualityError) as exc_info,
    ):
        await _stage_data("scalping")
    assert exc_info.value.reason_code is ReasonCode.DATA_STALE

    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch("worker.cycle._get_stage_candles", return_value=[malformed_candle]),
    ):
        await run_cycle("scalping")

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    stages = [entry["stage"] for entry in logs if entry.get("event") == "cycle_stage"]
    aborts = [entry for entry in logs if entry.get("event") == "cycle_aborted"]

    assert stages == ["halt_check"]
    assert len(aborts) == 1
    assert aborts[0]["level"] == "warning"
    assert aborts[0]["outcome"] == "ABORT"
    assert aborts[0]["reason_code"] == ReasonCode.DATA_MALFORMED
    assert not any(entry.get("event") == "cycle_complete" for entry in logs)
