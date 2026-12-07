"""Unit tests for shared.logging_config and per-cycle trace_id logging."""

from __future__ import annotations

import io
import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import structlog

from shared.logging_config import LOG_FORMAT_ENV_VAR, REDACTED_VALUE, configure_logging, get_logger
from worker.main import make_cycle_fn
from worker.strategy.regime import RegimeClassification
from worker.tests.conftest import make_long_structure


def test_configure_logging_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """configure_logging uses JSONRenderer by default and ConsoleRenderer for LOG_FORMAT=console."""
    buf = io.StringIO()
    monkeypatch.delenv(LOG_FORMAT_ENV_VAR, raising=False)
    configure_logging(stream=buf)

    root_handlers = logging.getLogger().handlers
    assert len(root_handlers) == 1
    formatter = root_handlers[0].formatter
    assert isinstance(formatter, structlog.stdlib.ProcessorFormatter)
    assert isinstance(formatter.processors[-1], structlog.processors.JSONRenderer)

    monkeypatch.setenv(LOG_FORMAT_ENV_VAR, "console")
    configure_logging(stream=buf)
    formatter_console = logging.getLogger().handlers[0].formatter
    assert isinstance(formatter_console, structlog.stdlib.ProcessorFormatter)
    assert isinstance(formatter_console.processors[-1], structlog.dev.ConsoleRenderer)


def test_logger_binds_trace_id() -> None:
    """Bound trace_id and routed stdlib logger fields serialize into JSON output."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)

    log = get_logger("worker.test").bind(trace_id="abc123def456")
    log.info("heartbeat_ok", symbol="ETHUSD")

    payload = json.loads(buf.getvalue().strip())
    assert payload["event"] == "heartbeat_ok"
    assert payload["trace_id"] == "abc123def456"
    assert payload["symbol"] == "ETHUSD"
    assert payload["level"] == "info"
    assert "timestamp" in payload


async def test_cycle_generates_trace_id() -> None:
    """Each cycle invocation generates a unique 32-char trace_id and clears contextvars."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)

    cycle_fn = make_cycle_fn("intraday")
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    mock_buf = MagicMock()
    mock_buf.get_candles = MagicMock(return_value=[MagicMock()])
    sample_regime = RegimeClassification(
        symbol="ETHUSD",
        mode="intraday",
        regime="TRENDING",
        direction="UP",
        adx_value=30.0,
        atr_ratio=1.0,
        ema200_slope=0.01,
        hysteresis_state="TREND_ACTIVE",
        mtf_aligned=True,
    )
    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch("worker.cycle.get_cached_gate", new=AsyncMock(return_value=None)),
        patch("worker.cycle.set_cached_gate", new=AsyncMock(return_value=None)),
        patch("worker.cycle.get_default_buffer", return_value=mock_buf),
        patch("worker.cycle.check_pre_trade_gate", return_value=(None, {})),
        patch("worker.cycle.classify_regime", new=AsyncMock(return_value=sample_regime)),
        patch(
            "worker.cycle.check_mtf_alignment",
            new=AsyncMock(return_value=([sample_regime], {})),
        ),
        patch("worker.cycle.save_state", new=AsyncMock(return_value=None)),
        patch("worker.cycle.save_snapshot", new=AsyncMock(return_value=None)),
        patch(
            "worker.cycle.detect_structure",
            return_value=make_long_structure(mode="intraday"),
        ),
        patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None)),
        patch("worker.cycle.auto_resume_check", new=AsyncMock(return_value=False)),
        patch(
            "worker.cycle._stage_risk",
            new=AsyncMock(side_effect=lambda _mode, intents: intents),
        ),
    ):
        await cycle_fn()
        await cycle_fn()

    lines = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    start_lines = [entry for entry in lines if entry["event"] == "cycle_start"]
    assert len(start_lines) == 2
    assert start_lines[0]["mode"] == "intraday"
    assert len(start_lines[0]["trace_id"]) == 32
    assert len(start_lines[1]["trace_id"]) == 32
    assert start_lines[0]["trace_id"] != start_lines[1]["trace_id"]
    assert structlog.contextvars.get_contextvars() == {}


def test_sensitive_data_not_logged() -> None:
    """Sensitive keys and inline postgresql:// / sb_secret_ strings are redacted."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)

    log = get_logger("worker.security")
    log.info(
        "config_loaded",
        api_key="12345",  # pragma: allowlist secret
        dsn="postgresql://u:dummy_pw@localhost/db",  # pragma: allowlist secret
        detail="connected via postgresql://u:dummy_pw@localhost/db",  # pragma: allowlist secret
        raw_sb="sb_secret_dummy_value_999",  # pragma: allowlist secret
        safe_field="ETHUSD",
    )

    raw_output = buf.getvalue().strip()
    payload = json.loads(raw_output)
    assert payload["api_key"] == REDACTED_VALUE
    assert payload["dsn"] == REDACTED_VALUE
    assert "dummy_pw" not in raw_output
    assert "sb_secret_dummy_value_999" not in raw_output
    assert payload["safe_field"] == "ETHUSD"
