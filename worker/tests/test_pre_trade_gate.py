"""Unit tests for pre-trade gate evaluation, Redis gate cache, warmup, and cycle wiring."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.candle import Candle
from shared.schemas.strategy_config import GateConfig
from worker.cycle import run_cycle
from worker.data.candle_buffer import CandleBuffer
from worker.data.delta_ws import DEFAULT_SYMBOLS, DEFAULT_TIMEFRAMES
from worker.data.rest_client import DeltaRestClient, RateLimitExceeded
from worker.data.warmup import warmup_buffer
from worker.gates.gate_cache import (
    compute_gate_cache_ttl,
    get_cached_gate,
    set_cached_gate,
)
from worker.gates.pre_trade import check_pre_trade_gate
from worker.strategy.regime import RegimeClassification
from worker.tests.conftest import make_long_structure


def _gate_cfg() -> GateConfig:
    """Return representative GateConfig bounds matching strategy_scalping.yaml."""
    return GateConfig(
        adx_min=20.0,
        choppiness_max=60.0,
        atr_ratio_min=0.8,
        rvol_min=1.0,
        bb_width_min=0.005,
    )


def _dummy_candles(count: int = 120) -> list[Candle]:
    """Build valid immutable Candle sequence for gate/warmup tests."""
    base_ts = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    return [
        Candle(
            symbol="ETHUSD",
            timeframe="5m",
            ts_utc=base_ts + timedelta(minutes=5 * idx),
            open=100.0 + idx * 0.5,
            high=101.0 + idx * 0.5,
            low=99.5 + idx * 0.5,
            close=100.5 + idx * 0.5,
            volume=100.0,
        )
        for idx in range(count)
    ]


def _passing_indicators() -> dict[str, float]:
    """Return an indicator snapshot meeting all GateConfig thresholds."""
    return {
        "adx": 28.0,
        "choppiness": 42.0,
        "atr": 12.0,
        "atr_ma_50": 10.0,
        "atr_ratio": 1.2,
        "rvol": 1.35,
        "bb_width": 0.015,
    }


def test_gate_passes_when_all_conditions_met() -> None:
    """Gate returns (None, indicators) when all 5 indicator thresholds pass."""
    indicators = _passing_indicators()
    with patch("worker.gates.pre_trade.compute_indicators", return_value=indicators):
        reason, out = check_pre_trade_gate(_dummy_candles(), _gate_cfg())

    assert reason is None
    assert out == indicators


def test_gate_blocks_when_adx_too_low() -> None:
    """Low ADX below adx_min returns GATE_BLOCKED with indicators."""
    indicators = {**_passing_indicators(), "adx": 15.0}
    with patch("worker.gates.pre_trade.compute_indicators", return_value=indicators):
        reason, out = check_pre_trade_gate(_dummy_candles(), _gate_cfg())

    assert reason is ReasonCode.GATE_BLOCKED
    assert out["adx"] == 15.0


def test_gate_blocks_when_choppiness_too_high() -> None:
    """High Choppiness above choppiness_max returns GATE_BLOCKED."""
    indicators = {**_passing_indicators(), "choppiness": 65.0}
    with patch("worker.gates.pre_trade.compute_indicators", return_value=indicators):
        reason, out = check_pre_trade_gate(_dummy_candles(), _gate_cfg())

    assert reason is ReasonCode.GATE_BLOCKED
    assert out["choppiness"] == 65.0


def test_gate_blocks_when_rvol_too_low() -> None:
    """Low RVOL below rvol_min returns GATE_BLOCKED."""
    indicators = {**_passing_indicators(), "rvol": 0.6}
    with patch("worker.gates.pre_trade.compute_indicators", return_value=indicators):
        reason, out = check_pre_trade_gate(_dummy_candles(), _gate_cfg())

    assert reason is ReasonCode.GATE_BLOCKED
    assert out["rvol"] == 0.6


def test_gate_blocks_when_bb_width_too_narrow() -> None:
    """Narrow fractional BB width below bb_width_min returns GATE_BLOCKED."""
    indicators = {**_passing_indicators(), "bb_width": 0.002}
    with patch("worker.gates.pre_trade.compute_indicators", return_value=indicators):
        reason, out = check_pre_trade_gate(_dummy_candles(), _gate_cfg())

    assert reason is ReasonCode.GATE_BLOCKED
    assert out["bb_width"] == 0.002


def test_gate_blocks_when_insufficient_candles() -> None:
    """Insufficient history (< 100 bars) returns GATE_BLOCKED with empty dict."""
    reason, out = check_pre_trade_gate(_dummy_candles(30), _gate_cfg())
    assert reason is ReasonCode.GATE_BLOCKED
    assert out == {}


async def test_gate_uses_redis_cache_on_repeat_call() -> None:
    """Second _stage_gate cycle uses cached Redis result without recomputing indicators."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    store: dict[str, str] = {}

    mock_redis = MagicMock()
    mock_redis.get = AsyncMock(side_effect=lambda k: store.get(k))

    async def _fake_set(key: str, val: str, *, ex: int) -> bool:
        assert ex == compute_gate_cache_ttl(60) == 30
        store[key] = val
        return True

    mock_redis.set = AsyncMock(side_effect=_fake_set)

    await set_cached_gate(
        "ETHUSD",
        "5m",
        "v1",
        {"passed": True, "indicators": _passing_indicators(), "reason": None},
        ttl=compute_gate_cache_ttl(60),
        redis_client=mock_redis,
    )
    cached = await get_cached_gate("ETHUSD", "5m", "v1", redis_client=mock_redis)
    assert cached is not None
    assert cached["passed"] is True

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
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch(
            "worker.cycle.get_cached_gate",
            new=AsyncMock(return_value={"passed": True, "indicators": {}}),
        ),
        patch("worker.cycle.check_pre_trade_gate") as mock_eval,
        patch("worker.cycle.classify_regime", new=AsyncMock(return_value=sample_regime)),
        patch(
            "worker.cycle.check_mtf_alignment",
            new=AsyncMock(return_value=([sample_regime], {})),
        ),
        patch("worker.cycle.save_state", new=AsyncMock(return_value=None)),
        patch("worker.cycle.save_snapshot", new=AsyncMock(return_value=None)),
        patch("worker.cycle.detect_structure", return_value=make_long_structure()),
        patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None)),
    ):
        await run_cycle("scalping")

    mock_eval.assert_not_called()


async def test_warmup_buffer_fetches_all_streams() -> None:
    """warmup_buffer sequentially hydrates all 9 (symbol, timeframe) streams."""
    buffer = CandleBuffer()
    mock_rest = MagicMock(spec=DeltaRestClient)
    sample_bars = _dummy_candles(5)
    mock_rest.fetch_candles = AsyncMock(return_value=sample_bars)

    counts = await warmup_buffer(
        mock_rest,
        buffer,
        symbols=DEFAULT_SYMBOLS,
        timeframes=DEFAULT_TIMEFRAMES,
        min_candles=100,
    )

    assert len(counts) == len(DEFAULT_SYMBOLS) * len(DEFAULT_TIMEFRAMES) == 9
    assert mock_rest.fetch_candles.await_count == 9
    assert all(count == 5 for count in counts.values())


async def test_warmup_buffer_handles_partial_failure() -> None:
    """Failure on one stream logs warning and allows remaining streams to hydrate."""
    buffer = CandleBuffer()
    mock_rest = MagicMock(spec=DeltaRestClient)
    bars = _dummy_candles(3)

    async def _fetch_side_effect(
        *,
        symbol: str,
        timeframe: str,
        start_ts: int,
        end_ts: int,
    ) -> list[Candle]:
        _ = (timeframe, start_ts, end_ts)
        if symbol == "PAXGUSD":
            raise RateLimitExceeded("rate_limited")
        return bars

    mock_rest.fetch_candles = AsyncMock(side_effect=_fetch_side_effect)

    counts = await warmup_buffer(
        mock_rest,
        buffer,
        symbols=("BTCUSD", "PAXGUSD"),
        timeframes=("5m",),
        min_candles=100,
    )

    assert counts == {("BTCUSD", "5m"): 3, ("PAXGUSD", "5m"): 0}


async def test_cycle_aborts_on_all_symbols_gate_blocked() -> None:
    """When all 3 symbols fail gate checks, run_cycle logs 1 aggregate stage and aborts."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    mock_buf = MagicMock()
    mock_buf.get_candles = MagicMock(return_value=None)

    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch("worker.cycle.get_cached_gate", new=AsyncMock(return_value=None)),
        patch("worker.cycle.set_cached_gate", new=AsyncMock(return_value=None)),
        patch("worker.cycle.get_default_buffer", return_value=mock_buf),
    ):
        await run_cycle("scalping")

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    gate_logs = [e for e in logs if e.get("event") == "cycle_stage" and e.get("stage") == "gate"]
    aborts = [e for e in logs if e.get("event") == "cycle_aborted"]

    assert len(gate_logs) == 1
    assert gate_logs[0]["passed_symbols"] == []
    assert gate_logs[0]["blocked_symbols"] == list(DEFAULT_SYMBOLS)
    assert len(aborts) == 1
    assert aborts[0]["reason_code"] == ReasonCode.GATE_BLOCKED.value
    assert not any(e.get("event") == "cycle_complete" for e in logs)


async def test_cycle_proceeds_if_any_symbol_passes() -> None:
    """When 1 symbol passes and 2 block, cycle continues to completion."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    mock_buf = MagicMock()
    mock_buf.get_candles = MagicMock(return_value=_dummy_candles())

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
        patch(
            "worker.cycle.check_pre_trade_gate",
            side_effect=[
                (ReasonCode.GATE_BLOCKED, {}),
                (None, _passing_indicators()),
                (ReasonCode.GATE_BLOCKED, {}),
            ],
        ),
        patch("worker.cycle.classify_regime", new=AsyncMock(return_value=sample_regime)),
        patch(
            "worker.cycle.check_mtf_alignment",
            new=AsyncMock(return_value=([sample_regime], {})),
        ),
        patch("worker.cycle.save_state", new=AsyncMock(return_value=None)),
        patch("worker.cycle.save_snapshot", new=AsyncMock(return_value=None)),
        patch("worker.cycle.detect_structure", return_value=make_long_structure()),
        patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None)),
    ):
        await run_cycle("scalping")

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    gate_logs = [e for e in logs if e.get("event") == "cycle_stage" and e.get("stage") == "gate"]
    assert len(gate_logs) == 1
    assert gate_logs[0]["passed_symbols"] == ["ETHUSD"]
    assert gate_logs[0]["blocked_symbols"] == ["BTCUSD", "PAXGUSD"]
    assert logs[-1]["event"] == "cycle_complete"
