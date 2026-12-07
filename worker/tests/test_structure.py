"""Unit and integration tests for Task 7.1 pyvsmc structure detection."""

from __future__ import annotations

import io
import json
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
from pyvsmc.order_blocks import OrderBlockResult

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.candle import Candle
from shared.schemas.config_loader import load_strategy_config
from shared.schemas.strategy_config import StructureConfig
from worker.cycle import run_cycle
from worker.data.candle_buffer import CandleBuffer
from worker.gates.indicators import MIN_CANDLES_FOR_INDICATORS
from worker.strategy.regime import RegimeClassification
from worker.strategy.structure import SWEEP_RECENCY_BARS, detect_structure
from worker.tests.conftest import (
    make_long_structure,
    make_synthetic_candles_sweep_ob,
)


def test_detect_bullish_sweep_with_unmitigated_ob() -> None:
    """Bullish SSL sweep + unmitigated bullish OB yields valid LONG StructureState."""
    cfg = load_strategy_config("scalping").structure
    candles = make_synthetic_candles_sweep_ob("bullish", n=150)

    state = detect_structure("ETHUSD", "scalping", candles, cfg)

    assert state.signal == "LONG"
    assert state.sweep_type == "bullish"
    assert state.sweep_level == 104.5
    assert state.ob_zone_high == 100.5
    assert state.ob_zone_low == 99.5
    assert state.ob_zone_low < state.ob_zone_high
    assert state.confluence_score >= cfg.confluence_min_score
    assert state.reason_code is None
    assert state.ts_utc == candles[-1].ts_utc


def test_detect_bearish_sweep_with_unmitigated_ob() -> None:
    """Bearish BSL sweep + unmitigated bearish OB yields valid SHORT StructureState."""
    cfg = load_strategy_config("scalping").structure
    candles = make_synthetic_candles_sweep_ob("bearish", n=150)

    state = detect_structure("ETHUSD", "scalping", candles, cfg)

    assert state.signal == "SHORT"
    assert state.sweep_type == "bearish"
    assert state.sweep_level == 96.0
    assert state.ob_zone_high == 101.5
    assert state.ob_zone_low == 99.5
    assert state.ob_zone_low < state.ob_zone_high
    assert state.confluence_score >= cfg.confluence_min_score
    assert state.reason_code is None


def test_no_signal_when_sweep_too_old() -> None:
    """Sweeps older than SWEEP_RECENCY_BARS (5) bars are rejected with NONE."""
    cfg = load_strategy_config("scalping").structure
    candles = make_synthetic_candles_sweep_ob("bullish", n=150)
    last_ts = candles[-1].ts_utc
    # Append SWEEP_RECENCY_BARS neutral candles so the sweep bar sits at n - 6.
    for offset in range(1, SWEEP_RECENCY_BARS + 1):
        candles.append(
            Candle(
                symbol="ETHUSD",
                timeframe="5m",
                ts_utc=last_ts + timedelta(minutes=5 * offset),
                open=105.0,
                high=106.0,
                low=104.6,
                close=105.5,
                volume=100.0,
            )
        )

    state = detect_structure("ETHUSD", "scalping", candles, cfg)

    assert state.signal == "NONE"
    assert state.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE


def test_no_signal_when_sweep_re_broken() -> None:
    """Recent sweep whose swept level is invalidated by latest close returns NONE."""
    cfg = load_strategy_config("scalping").structure
    candles = make_synthetic_candles_sweep_ob("bullish", n=150)
    last_ts = candles[-1].ts_utc
    # Next closed bar breaks back below sweep_level (104.5) while avoiding another low sweep.
    candles.append(
        Candle(
            symbol="ETHUSD",
            timeframe="5m",
            ts_utc=last_ts + timedelta(minutes=5),
            open=105.5,
            high=105.5,
            low=103.6,
            close=103.8,
            volume=150.0,
        )
    )

    state = detect_structure("ETHUSD", "scalping", candles, cfg)

    assert state.signal == "NONE"
    assert state.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE


def test_no_signal_when_ob_mitigated() -> None:
    """Mitigated OBs are excluded deterministically and return NONE."""
    cfg = load_strategy_config("scalping").structure
    candles = make_synthetic_candles_sweep_ob("bullish", n=150)
    n = len(candles)
    bullish_ob = np.zeros(n, dtype=bool)
    bullish_ob[n - 25] = True
    mitigated = np.zeros(n, dtype=bool)
    mitigated[n - 25] = True
    validated = np.full(n, -1, dtype=np.int64)
    validated[n - 25] = n - 23
    ob_high = np.full(n, np.nan, dtype=np.float64)
    ob_low = np.full(n, np.nan, dtype=np.float64)
    ob_high[n - 25] = 100.5
    ob_low[n - 25] = 99.5

    mock_obs = OrderBlockResult(
        bullish_ob=bullish_ob,
        bearish_ob=np.zeros(n, dtype=bool),
        ob_high=ob_high,
        ob_low=ob_low,
        ob_type=np.full(n, "", dtype=object),
        validated_index=validated,
        impulse_type=np.full(n, "", dtype=object),
        mitigated=mitigated,
        mitigated_index=np.full(n, n - 5, dtype=np.int64),
        is_breaker=np.zeros(n, dtype=bool),
        breaker_index=np.full(n, -1, dtype=np.int64),
    )
    with patch("worker.strategy.structure.pyvsmc.detect_order_blocks", return_value=mock_obs):
        state = detect_structure("ETHUSD", "scalping", candles, cfg)

    assert state.signal == "NONE"
    assert state.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE


def test_no_signal_when_ob_is_breaker() -> None:
    """Invalidated breaker OBs (is_breaker=True) are excluded and return NONE."""
    cfg = load_strategy_config("scalping").structure
    candles = make_synthetic_candles_sweep_ob("bullish", n=150)
    n = len(candles)
    bullish_ob = np.zeros(n, dtype=bool)
    bullish_ob[n - 25] = True
    is_breaker = np.zeros(n, dtype=bool)
    is_breaker[n - 25] = True
    validated = np.full(n, -1, dtype=np.int64)
    validated[n - 25] = n - 23
    ob_high = np.full(n, np.nan, dtype=np.float64)
    ob_low = np.full(n, np.nan, dtype=np.float64)
    ob_high[n - 25] = 100.5
    ob_low[n - 25] = 99.5

    mock_obs = OrderBlockResult(
        bullish_ob=bullish_ob,
        bearish_ob=np.zeros(n, dtype=bool),
        ob_high=ob_high,
        ob_low=ob_low,
        ob_type=np.full(n, "", dtype=object),
        validated_index=validated,
        impulse_type=np.full(n, "", dtype=object),
        mitigated=np.zeros(n, dtype=bool),
        mitigated_index=np.full(n, -1, dtype=np.int64),
        is_breaker=is_breaker,
        breaker_index=np.full(n, n - 4, dtype=np.int64),
    )
    with patch("worker.strategy.structure.pyvsmc.detect_order_blocks", return_value=mock_obs):
        state = detect_structure("ETHUSD", "scalping", candles, cfg)

    assert state.signal == "NONE"
    assert state.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE


def test_no_signal_when_ob_low_eq_high() -> None:
    """Doji guard rejects zero-width OBs (ob_low == ob_high) before Schema construction."""
    cfg = load_strategy_config("scalping").structure
    candles = make_synthetic_candles_sweep_ob("bullish", n=150)
    n = len(candles)
    bullish_ob = np.zeros(n, dtype=bool)
    bullish_ob[n - 25] = True
    validated = np.full(n, -1, dtype=np.int64)
    validated[n - 25] = n - 23
    ob_high = np.full(n, np.nan, dtype=np.float64)
    ob_low = np.full(n, np.nan, dtype=np.float64)
    ob_high[n - 25] = 100.0
    ob_low[n - 25] = 100.0

    mock_obs = OrderBlockResult(
        bullish_ob=bullish_ob,
        bearish_ob=np.zeros(n, dtype=bool),
        ob_high=ob_high,
        ob_low=ob_low,
        ob_type=np.full(n, "", dtype=object),
        validated_index=validated,
        impulse_type=np.full(n, "", dtype=object),
        mitigated=np.zeros(n, dtype=bool),
        mitigated_index=np.full(n, -1, dtype=np.int64),
        is_breaker=np.zeros(n, dtype=bool),
        breaker_index=np.full(n, -1, dtype=np.int64),
    )
    with patch("worker.strategy.structure.pyvsmc.detect_order_blocks", return_value=mock_obs):
        state = detect_structure("ETHUSD", "scalping", candles, cfg)

    assert state.signal == "NONE"
    assert state.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE


def test_no_signal_when_confluence_below_min_score() -> None:
    """Scores below cfg.confluence_min_score fail closed with STRUCTURE_NO_CONFLUENCE."""
    strict_cfg = StructureConfig(
        sweep_lookback=20,
        ob_lookback=5,
        zone_mode="body",
        confluence_min_score=0.9,
    )
    candles = make_synthetic_candles_sweep_ob("bullish", n=150)

    state = detect_structure("ETHUSD", "scalping", candles, strict_cfg)

    assert state.confluence_score == 0.8
    assert state.signal == "NONE"
    assert state.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE


def test_insufficient_candles_fails_closed() -> None:
    """Fewer than MIN_CANDLES_FOR_INDICATORS bars fails closed with NONE."""
    cfg = load_strategy_config("scalping").structure
    short_bars = make_synthetic_candles_sweep_ob("bullish", n=150)[: MIN_CANDLES_FOR_INDICATORS - 1]

    state = detect_structure("ETHUSD", "scalping", short_bars, cfg)

    assert state.signal == "NONE"
    assert state.confluence_score == 0.0
    assert state.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE


def test_no_lookahead() -> None:
    """Processing prefix candles[:k] does not see future sweep bars at index k or beyond."""
    cfg = load_strategy_config("scalping").structure
    full = make_synthetic_candles_sweep_ob("bullish", n=150)
    prefix = full[:-1]  # Exclude final sweep bar at index 149.

    prefix_state = detect_structure("ETHUSD", "scalping", prefix, cfg)
    full_state = detect_structure("ETHUSD", "scalping", full, cfg)

    assert prefix_state.signal == "NONE"
    assert prefix_state.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE
    assert full_state.signal == "LONG"


def test_performance_300_candles_under_1s() -> None:
    """pyvsmc detection on 300 candles completes well under 1.0s."""
    cfg = load_strategy_config("scalping").structure
    candles = make_synthetic_candles_sweep_ob("bullish", n=300)
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)

    start = time.perf_counter()
    state = detect_structure("ETHUSD", "scalping", candles, cfg)
    elapsed_sec = time.perf_counter() - start
    elapsed_ms = round(elapsed_sec * 1000.0, 3)

    assert state.signal == "LONG"
    assert elapsed_sec < 1.0
    from shared.logging_config import get_logger

    get_logger(__name__).info("structure_benchmark_300", elapsed_ms=elapsed_ms)


async def test_cycle_aborts_when_all_symbols_none() -> None:
    """run_cycle aborts with STRUCTURE_NO_CONFLUENCE when all aligned symbols emit NONE."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    aligned = [
        RegimeClassification(
            symbol="ETHUSD",
            mode="scalping",
            regime="TRENDING",
            direction="UP",
            adx_value=30.0,
            atr_ratio=1.0,
            ema200_slope=0.01,
            hysteresis_state="TREND_ACTIVE",
            upper_tf_regime="TRENDING",
            mtf_aligned=True,
        )
    ]
    none_state = detect_structure(
        "ETHUSD", "scalping", [], load_strategy_config("scalping").structure
    )
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=make_synthetic_candles_sweep_ob("bullish", n=150))

    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch(
            "worker.cycle.get_cached_gate",
            new=AsyncMock(return_value={"passed": True, "indicators": {}}),
        ),
        patch("worker.cycle.get_default_buffer", return_value=mock_buf),
        patch("worker.cycle.classify_regime", new=AsyncMock(return_value=aligned[0])),
        patch("worker.cycle.check_mtf_alignment", new=AsyncMock(return_value=(aligned, {}))),
        patch("worker.cycle.save_state", new=AsyncMock(return_value=None)),
        patch("worker.cycle.save_snapshot", new=AsyncMock(return_value=None)),
        patch("worker.cycle.detect_structure", return_value=none_state),
        patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None)),
    ):
        await run_cycle("scalping")

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    aborts = [entry for entry in logs if entry.get("event") == "cycle_aborted"]
    assert len(aborts) == 1
    assert aborts[0]["reason_code"] == ReasonCode.STRUCTURE_NO_CONFLUENCE.value
    assert not any(entry.get("event") == "cycle_complete" for entry in logs)


async def test_cycle_proceeds_when_some_symbols_have_confluence() -> None:
    """When 1 symbol has LONG confluence and 2 emit NONE, cycle proceeds to completion."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    cfg = load_strategy_config("scalping").structure
    aligned = [
        RegimeClassification(
            symbol=sym,
            mode="scalping",
            regime="TRENDING",
            direction="UP",
            adx_value=30.0,
            atr_ratio=1.0,
            ema200_slope=0.01,
            hysteresis_state="TREND_ACTIVE",
            upper_tf_regime="TRENDING",
            mtf_aligned=True,
        )
        for sym in ("BTCUSD", "ETHUSD", "PAXGUSD")
    ]
    none_btc = detect_structure("BTCUSD", "scalping", [], cfg)
    long_eth = make_long_structure("ETHUSD", "scalping")
    none_paxg = detect_structure("PAXGUSD", "scalping", [], cfg)
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=make_synthetic_candles_sweep_ob("bullish", n=150))

    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch(
            "worker.cycle.get_cached_gate",
            new=AsyncMock(return_value={"passed": True, "indicators": {}}),
        ),
        patch("worker.cycle.get_default_buffer", return_value=mock_buf),
        patch("worker.cycle.classify_regime", new=AsyncMock(side_effect=aligned)),
        patch("worker.cycle.check_mtf_alignment", new=AsyncMock(return_value=(aligned, {}))),
        patch("worker.cycle.save_state", new=AsyncMock(return_value=None)),
        patch("worker.cycle.save_snapshot", new=AsyncMock(return_value=None)),
        patch("worker.cycle.detect_structure", side_effect=[none_btc, long_eth, none_paxg]),
        patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None)),
    ):
        await run_cycle("scalping")

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    struct_logs = [
        e for e in logs if e.get("event") == "cycle_stage" and e.get("stage") == "structure"
    ]
    assert len(struct_logs) == 1
    assert struct_logs[0]["with_symbols"] == ["ETHUSD"]
    assert struct_logs[0]["no_confluence"] == ["BTCUSD", "PAXGUSD"]
    assert logs[-1]["event"] == "cycle_complete"
    _ = datetime.now(UTC)
