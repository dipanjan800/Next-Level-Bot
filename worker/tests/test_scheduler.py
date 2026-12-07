"""Unit tests for worker.scheduler and worker.main heartbeat setup."""

from __future__ import annotations

import inspect
import io
import json
from unittest.mock import AsyncMock, MagicMock, patch

from shared.logging_config import configure_logging
from shared.schemas.aliases import Mode
from shared.schemas.config_loader import load_strategy_config
from worker.main import MODES, make_cycle_fn
from worker.scheduler import (
    DEFAULT_COALESCE,
    DEFAULT_MAX_INSTANCES,
    DEFAULT_MISFIRE_GRACE_TIME_SEC,
    SCHEDULER_TIMEZONE,
    create_scheduler,
    register_mode_job,
)
from worker.strategy.regime import RegimeClassification
from worker.tests.conftest import make_long_structure


async def _noop_cycle() -> None:
    """Minimal async callback used when testing scheduler job registration."""
    return


def test_create_scheduler_timezone() -> None:
    """Scheduler is pinned to Asia/Kolkata timezone."""
    scheduler = create_scheduler()
    assert str(scheduler.timezone) == SCHEDULER_TIMEZONE


def test_scheduler_job_defaults() -> None:
    """Scheduler enforces coalesce=True, max_instances=1, misfire_grace_time=30."""
    scheduler = create_scheduler()
    defaults = scheduler._job_defaults
    assert defaults["coalesce"] is DEFAULT_COALESCE
    assert defaults["max_instances"] == DEFAULT_MAX_INSTANCES
    assert defaults["misfire_grace_time"] == DEFAULT_MISFIRE_GRACE_TIME_SEC


def test_register_mode_job_adds_job() -> None:
    """register_mode_job creates a cycle_{mode} interval job with exact seconds."""
    scheduler = create_scheduler()
    register_mode_job(scheduler, "scalping", 60, _noop_cycle)

    job = scheduler.get_job("cycle_scalping")
    assert job is not None
    assert int(job.trigger.interval.total_seconds()) == 60


def test_register_three_modes() -> None:
    """Registering all three modes schedules 60s, 180s, and 600s jobs from YAML."""
    scheduler = create_scheduler()
    expected_seconds: dict[Mode, int] = {"scalping": 60, "intraday": 180, "swing": 600}

    for mode in MODES:
        cfg = load_strategy_config(mode)
        register_mode_job(scheduler, mode, cfg.cycle_seconds, _noop_cycle)

    jobs = scheduler.get_jobs()
    assert len(jobs) == 3
    for mode, seconds in expected_seconds.items():
        job = scheduler.get_job(f"cycle_{mode}")
        assert job is not None
        assert int(job.trigger.interval.total_seconds()) == seconds


async def test_replace_existing() -> None:
    """Re-registering an existing mode replaces the job without duplication."""
    scheduler = create_scheduler()
    for mode in MODES:
        cfg = load_strategy_config(mode)
        register_mode_job(scheduler, mode, cfg.cycle_seconds, _noop_cycle)

    scheduler.start()
    try:
        register_mode_job(scheduler, "scalping", 120, _noop_cycle)
        jobs = scheduler.get_jobs()
        assert len(jobs) == 3
        scalping_job = scheduler.get_job("cycle_scalping")
        assert scalping_job is not None
        assert int(scalping_job.trigger.interval.total_seconds()) == 120
    finally:
        scheduler.shutdown(wait=False)


async def test_make_cycle_fn_logs_and_returns_none() -> None:
    """make_cycle_fn returns an awaitable that runs run_cycle and logs cycle_start JSON."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    cycle_fn = make_cycle_fn("scalping")

    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    mock_buf = MagicMock()
    mock_buf.get_candles = MagicMock(return_value=[MagicMock()])
    sample_regime = RegimeClassification(
        symbol="ETHUSD",
        mode="scalping",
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
        patch("worker.cycle.detect_structure", return_value=make_long_structure()),
        patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None)),
        patch("worker.cycle.auto_resume_check", new=AsyncMock(return_value=False)),
        patch(
            "worker.cycle._stage_risk",
            new=AsyncMock(side_effect=lambda _mode, intents: intents),
        ),
    ):
        awaitable = cycle_fn()
        assert inspect.isawaitable(awaitable)
        await awaitable

    lines = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert lines[0]["event"] == "cycle_start"
    assert lines[0]["mode"] == "scalping"
    assert len(lines[0]["trace_id"]) == 32
    assert "cycle_ts" in lines[0]
    assert lines[-1]["event"] == "cycle_complete"
