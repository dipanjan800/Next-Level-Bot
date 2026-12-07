"""Unit and integration tests for Task 7.2 SwingStrategy and structure_signals persistence."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.aliases import RegimeType
from shared.schemas.candle import Candle
from shared.schemas.config_loader import load_strategy_config
from shared.schemas.structure import StructureState
from worker.cycle import run_cycle
from worker.data.candle_buffer import CandleBuffer
from worker.strategy import (
    STRATEGY_REGISTRY,
    RegimeClassification,
    SwingStrategy,
    evaluate_with_guards,
    get_strategy,
    save_structure_snapshot,
)
from worker.strategy.regime import RegimeDirection
from worker.tests.conftest import make_long_structure, make_short_structure


def _candles(count: int = 5) -> list[Candle]:
    """Build small ordered swing candles for strategy unit tests."""
    start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    return [
        Candle(
            symbol="ETHUSD",
            timeframe="1h",
            ts_utc=start + timedelta(hours=idx),
            open=3000.0 + idx,
            high=3010.0 + idx,
            low=2990.0 + idx,
            close=3005.0 + idx,
            volume=100.0,
        )
        for idx in range(count)
    ]


def _make_regime(
    regime: RegimeType = "TRENDING",
    direction: RegimeDirection = "UP",
    adx_value: float = 30.0,
) -> RegimeClassification:
    """Create synthetic RegimeClassification for swing mode tests."""
    return RegimeClassification(
        symbol="ETHUSD",
        mode="swing",
        regime=regime,
        direction=direction,
        adx_value=adx_value,
        atr_ratio=1.5 if regime == "HIGH_VOLATILITY" else 1.0,
        ema200_slope=0.01 if direction == "UP" else (-0.01 if direction == "DOWN" else 0.0),
        hysteresis_state="TREND_ACTIVE" if regime == "TRENDING" else "TREND_INACTIVE",
        upper_tf_regime=None,
        mtf_aligned=True,
    )


def _none_structure() -> StructureState:
    """Create a NONE StructureState instance."""
    return StructureState(
        symbol="ETHUSD",
        mode="swing",
        signal="NONE",
        sweep_type=None,
        sweep_level=None,
        ob_zone_high=None,
        ob_zone_low=None,
        confluence_score=0.0,
        reason_code=ReasonCode.STRUCTURE_NO_CONFLUENCE,
        ts_utc=datetime(2026, 12, 1, 4, 0, tzinfo=UTC),
    )


def test_swing_strategy_mode() -> None:
    """SwingStrategy.mode() returns 'swing'."""
    assert SwingStrategy.mode() == "swing"


async def test_swing_long_signal() -> None:
    """LONG structure + TRENDING UP regime emits LONG StrategySignal."""
    cfg = load_strategy_config("swing")
    strategy = SwingStrategy(cfg)
    candles = _candles()
    structure = make_long_structure(mode="swing")

    sig = await strategy.evaluate(candles, _make_regime("TRENDING", "UP"), structure)

    assert sig.signal == "LONG"
    assert sig.confidence == structure.confluence_score
    assert sig.reason_code is None
    assert sig.strategy_mode == "swing"
    assert sig.config_version == cfg.config_version
    assert sig.ts_utc == candles[-1].ts_utc


async def test_swing_short_signal() -> None:
    """SHORT structure + TRENDING DOWN regime emits SHORT StrategySignal."""
    cfg = load_strategy_config("swing")
    strategy = SwingStrategy(cfg)
    structure = make_short_structure(mode="swing")

    sig = await strategy.evaluate(_candles(), _make_regime("TRENDING", "DOWN"), structure)

    assert sig.signal == "SHORT"
    assert sig.confidence == structure.confluence_score
    assert sig.reason_code is None


async def test_swing_none_when_structure_none() -> None:
    """Missing structure or NONE structure returns NONE with STRUCTURE_NO_CONFLUENCE."""
    cfg = load_strategy_config("swing")
    strategy = SwingStrategy(cfg)

    sig_missing = await strategy.evaluate(_candles(), _make_regime("TRENDING", "UP"), None)
    sig_none = await strategy.evaluate(
        _candles(),
        _make_regime("TRENDING", "UP"),
        _none_structure(),
    )

    assert sig_missing.signal == "NONE"
    assert sig_missing.confidence == 0.0
    assert sig_missing.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE
    assert sig_none.signal == "NONE"
    assert sig_none.reason_code == ReasonCode.STRUCTURE_NO_CONFLUENCE


async def test_swing_none_when_regime_ranging() -> None:
    """LONG structure under RANGING regime returns NONE with REGIME_NO_TRADE."""
    cfg = load_strategy_config("swing")
    strategy = SwingStrategy(cfg)

    sig = await strategy.evaluate(
        _candles(),
        _make_regime("RANGING", "FLAT"),
        make_long_structure(mode="swing"),
    )

    assert sig.signal == "NONE"
    assert sig.confidence == 0.0
    assert sig.reason_code == ReasonCode.REGIME_NO_TRADE


async def test_swing_none_when_regime_high_volatility() -> None:
    """HIGH_VOLATILITY returns REGIME_NO_TRADE both via guard wrapper and direct evaluate()."""
    cfg = load_strategy_config("swing")
    strategy = SwingStrategy(cfg)
    structure = make_long_structure(mode="swing")
    hv_regime = _make_regime("HIGH_VOLATILITY", "UP")

    guarded = await evaluate_with_guards(strategy, _candles(), hv_regime, structure)
    direct = await strategy.evaluate(_candles(), hv_regime, structure)

    assert guarded.signal == "NONE"
    assert guarded.reason_code == ReasonCode.REGIME_NO_TRADE
    assert direct.signal == "NONE"
    assert direct.reason_code == ReasonCode.REGIME_NO_TRADE


async def test_swing_none_when_direction_mismatch() -> None:
    """LONG structure paired with TRENDING DOWN returns NONE with REGIME_NO_TRADE."""
    cfg = load_strategy_config("swing")
    strategy = SwingStrategy(cfg)

    sig = await strategy.evaluate(
        _candles(),
        _make_regime("TRENDING", "DOWN"),
        make_long_structure(mode="swing"),
    )

    assert sig.signal == "NONE"
    assert sig.reason_code == ReasonCode.REGIME_NO_TRADE


async def test_swing_confidence_version_and_mode() -> None:
    """Signal inherits confluence_score directly and sets config_version + strategy_mode."""
    cfg = load_strategy_config("swing")
    strategy = SwingStrategy(cfg)
    structure = make_long_structure(mode="swing").model_copy(update={"confluence_score": 0.72})

    sig = await strategy.evaluate(_candles(), _make_regime("TRENDING", "UP"), structure)

    assert sig.confidence == 0.72
    assert sig.config_version == cfg.config_version
    assert sig.strategy_mode == "swing"


def test_swing_registration() -> None:
    """Importing worker.strategy auto-registers SwingStrategy under 'swing'."""
    snapshot = dict(STRATEGY_REGISTRY)
    try:
        assert get_strategy("swing") is SwingStrategy
    finally:
        STRATEGY_REGISTRY.clear()
        STRATEGY_REGISTRY.update(snapshot)


async def test_save_structure_snapshot_inserts_row() -> None:
    """save_structure_snapshot inserts both passing and NONE rows into structure_signals."""
    cfg = load_strategy_config("swing")
    structure = make_long_structure("ETHUSD", "swing").model_copy(
        update={"confluence_score": 0.8126}
    )

    with patch(
        "worker.strategy.structure_state.execute", new=AsyncMock(return_value="INSERT 0 1")
    ) as ex:
        await save_structure_snapshot(structure, cfg)

    ex.assert_awaited_once()
    args = ex.call_args.args
    assert "INSERT INTO structure_signals" in args[0]
    assert args[1] == "ETHUSD"
    assert args[2] == "swing"
    assert args[3] == "LONG"
    assert args[4] == "bullish"
    assert args[5] == 3000.0
    assert args[6] == 3010.0
    assert args[7] == 2995.0
    assert args[8] == Decimal("0.813")
    assert args[9] is True
    assert args[10] is None
    assert args[11] == structure.ts_utc


async def test_save_structure_snapshot_db_error_does_not_raise() -> None:
    """DB failure during save_structure_snapshot logs WARNING and continues."""
    cfg = load_strategy_config("swing")
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)

    with patch(
        "worker.strategy.structure_state.execute",
        new=AsyncMock(side_effect=RuntimeError("db_down")),
    ):
        await save_structure_snapshot(_none_structure(), cfg)

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(
        entry.get("event") == "save_structure_snapshot_failed" and entry.get("level") == "warning"
        for entry in logs
    )


async def test_cycle_produces_signal_when_all_aligned() -> None:
    """End-to-end swing cycle saves structure_signals and emits LONG strategy signal."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    aligned = [
        RegimeClassification(
            symbol=sym,
            mode="swing",
            regime="TRENDING",
            direction="UP",
            adx_value=30.0,
            atr_ratio=1.0,
            ema200_slope=0.01,
            hysteresis_state="TREND_ACTIVE",
            upper_tf_regime=None,
            mtf_aligned=True,
        )
        for sym in ("BTCUSD", "ETHUSD", "PAXGUSD")
    ]
    structure = make_long_structure("ETHUSD", "swing")
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=_candles())

    none_btc = _none_structure().model_copy(update={"symbol": "BTCUSD"})
    none_paxg = _none_structure().model_copy(update={"symbol": "PAXGUSD"})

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
        patch("worker.cycle.detect_structure", side_effect=[none_btc, structure, none_paxg]),
        patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None)) as mock_ss,
        patch("worker.cycle.get_default_rest_client", return_value=None),
        patch("worker.cycle.compute_indicators", return_value={"atr": 50.0}),
        patch("worker.cycle.auto_resume_check", new=AsyncMock(return_value=False)),
        patch(
            "worker.cycle._stage_risk",
            new=AsyncMock(side_effect=lambda _mode, intents: intents),
        ),
    ):
        await run_cycle("swing")

    assert mock_ss.await_count == 3
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    strat_logs = [
        e for e in logs if e.get("event") == "cycle_stage" and e.get("stage") == "strategy"
    ]
    assert len(strat_logs) == 1
    assert strat_logs[0]["signals_count"] == 1
    assert strat_logs[0]["long_count"] == 1
    assert strat_logs[0]["short_count"] == 0
    assert strat_logs[0]["none_count"] == 0
    assert logs[-1]["event"] == "cycle_complete"
