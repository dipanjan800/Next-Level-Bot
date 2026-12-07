"""Unit tests for Task 6.2 multi-timeframe conflict resolver."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.aliases import Mode, RegimeType
from shared.schemas.candle import Candle
from worker.data.candle_buffer import CandleBuffer
from worker.gates.indicators import MIN_CANDLES_FOR_REGIME
from worker.strategy.mtf_resolver import check_mtf_alignment, is_mtf_aligned
from worker.strategy.regime import RegimeClassification, RegimeDirection
from worker.tests.conftest import make_long_structure


def _make_classification(
    *,
    symbol: str = "ETHUSD",
    mode: Mode = "scalping",
    regime: RegimeType = "TRENDING",
    direction: RegimeDirection = "UP",
    adx_value: float = 30.0,
) -> RegimeClassification:
    """Create a synthetic RegimeClassification instance for unit tests."""
    return RegimeClassification(
        symbol=symbol,
        mode=mode,
        regime=regime,
        direction=direction,
        adx_value=adx_value,
        atr_ratio=1.0,
        ema200_slope=0.01 if direction == "UP" else (-0.01 if direction == "DOWN" else 0.0),
        hysteresis_state="TREND_ACTIVE" if regime == "TRENDING" else "TREND_INACTIVE",
        upper_tf_regime=None,
        mtf_aligned=True,
    )


def _dummy_1h_candles(count: int = 230) -> list[Candle]:
    """Generate ordered 1h candles meeting MIN_CANDLES_FOR_REGIME."""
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


async def test_mtf_aligned_when_both_trending_same_direction() -> None:
    """TRENDING lower + TRENDING upper in matching direction stays aligned."""
    lower = _make_classification(regime="TRENDING", direction="UP")
    upper = _make_classification(mode="swing", regime="TRENDING", direction="UP")
    assert is_mtf_aligned(lower, upper) is True

    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=_dummy_1h_candles())
    with patch(
        "worker.strategy.mtf_resolver.classify_regime",
        new=AsyncMock(return_value=upper),
    ):
        resolved, conflicts = await check_mtf_alignment([lower], "scalping", mock_buf)

    assert len(resolved) == 1
    assert resolved[0].mtf_aligned is True
    assert resolved[0].upper_tf_regime == "TRENDING"
    assert conflicts == {}


async def test_mtf_conflict_when_opposite_directions() -> None:
    """TRENDING(UP) lower against TRENDING(DOWN) upper cancels with MTF_CONFLICT_CANCELLED."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    lower = _make_classification(regime="TRENDING", direction="UP")
    upper = _make_classification(mode="swing", regime="TRENDING", direction="DOWN")
    assert is_mtf_aligned(lower, upper) is False

    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=_dummy_1h_candles())
    with patch(
        "worker.strategy.mtf_resolver.classify_regime",
        new=AsyncMock(return_value=upper),
    ):
        resolved, conflicts = await check_mtf_alignment([lower], "intraday", mock_buf)

    assert resolved[0].mtf_aligned is False
    assert resolved[0].upper_tf_regime == "TRENDING"
    assert "ETHUSD" in conflicts
    assert conflicts["ETHUSD"]["lower_direction"] == "UP"
    assert conflicts["ETHUSD"]["upper_direction"] == "DOWN"
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(
        entry.get("reason_code") == ReasonCode.MTF_CONFLICT_CANCELLED.value for entry in logs
    )


async def test_mtf_conflict_when_lower_trending_upper_ranging() -> None:
    """Conservative matrix cancels lower TRENDING when 1h is RANGING."""
    lower = _make_classification(regime="TRENDING", direction="UP")
    upper = _make_classification(mode="swing", regime="RANGING", direction="FLAT")
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=_dummy_1h_candles())

    with patch("worker.strategy.mtf_resolver.classify_regime", new=AsyncMock(return_value=upper)):
        resolved, conflicts = await check_mtf_alignment([lower], "scalping", mock_buf)

    assert resolved[0].mtf_aligned is False
    assert resolved[0].upper_tf_regime == "RANGING"
    assert "ETHUSD" in conflicts


async def test_mtf_conflict_when_lower_trending_upper_high_vol() -> None:
    """Conservative matrix cancels lower TRENDING when 1h is HIGH_VOLATILITY."""
    lower = _make_classification(regime="TRENDING", direction="DOWN")
    upper = _make_classification(mode="swing", regime="HIGH_VOLATILITY", direction="DOWN")
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=_dummy_1h_candles())

    with patch("worker.strategy.mtf_resolver.classify_regime", new=AsyncMock(return_value=upper)):
        resolved, conflicts = await check_mtf_alignment([lower], "scalping", mock_buf)

    assert resolved[0].mtf_aligned is False
    assert resolved[0].upper_tf_regime == "HIGH_VOLATILITY"
    assert "ETHUSD" in conflicts


async def test_mtf_no_conflict_when_lower_ranging() -> None:
    """Lower RANGING never MTF-conflicts regardless of upper TF state."""
    lower = _make_classification(regime="RANGING", direction="FLAT")
    upper = _make_classification(mode="swing", regime="TRENDING", direction="DOWN")
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=_dummy_1h_candles())

    with patch("worker.strategy.mtf_resolver.classify_regime", new=AsyncMock(return_value=upper)):
        resolved, conflicts = await check_mtf_alignment([lower], "scalping", mock_buf)

    assert resolved[0].mtf_aligned is True
    assert resolved[0].upper_tf_regime == "TRENDING"
    assert conflicts == {}


async def test_mtf_no_conflict_when_lower_high_vol() -> None:
    """Lower HIGH_VOLATILITY does not raise MTF conflict; passed downstream to Phase 6.3."""
    lower = _make_classification(regime="HIGH_VOLATILITY", direction="UP")
    upper = _make_classification(mode="swing", regime="RANGING", direction="FLAT")
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=_dummy_1h_candles())

    with patch("worker.strategy.mtf_resolver.classify_regime", new=AsyncMock(return_value=upper)):
        resolved, conflicts = await check_mtf_alignment([lower], "intraday", mock_buf)

    assert resolved[0].mtf_aligned is True
    assert resolved[0].upper_tf_regime == "RANGING"
    assert conflicts == {}


async def test_mtf_swing_mode_skips_check() -> None:
    """Swing mode has no upper TF in v1; sets upper_tf_regime=None, mtf_aligned=True."""
    swing_item = _make_classification(mode="swing", regime="TRENDING", direction="UP")
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock()

    with patch("worker.strategy.mtf_resolver.classify_regime") as mock_classify:
        resolved, conflicts = await check_mtf_alignment([swing_item], "swing", mock_buf)

    mock_buf.get_candles.assert_not_called()
    mock_classify.assert_not_called()
    assert resolved[0].upper_tf_regime is None
    assert resolved[0].mtf_aligned is True
    assert conflicts == {}


async def test_mtf_insufficient_upper_tf_candles_returns_conflict() -> None:
    """Insufficient 1h candles (<211) fail closed to NO_TRADE_ZONE and cancel TRENDING."""
    lower = _make_classification(regime="TRENDING", direction="UP")
    empty_buf = CandleBuffer()
    mock_buf = MagicMock(wraps=empty_buf)

    resolved, conflicts = await check_mtf_alignment([lower], "scalping", mock_buf)

    mock_buf.get_candles.assert_called_once_with(
        "ETHUSD",
        "1h",
        min_required=MIN_CANDLES_FOR_REGIME,
    )
    assert resolved[0].upper_tf_regime == "NO_TRADE_ZONE"
    assert resolved[0].mtf_aligned is False
    assert "ETHUSD" in conflicts


async def test_mtf_1h_classification_is_read_only() -> None:
    """Upper-TF classification inside check_mtf_alignment never saves state or snapshots."""
    lower = _make_classification(regime="TRENDING", direction="UP")
    buf = CandleBuffer()
    buf.add_candles(_dummy_1h_candles(230))

    with (
        patch("worker.strategy.regime.get_previous_state", new=AsyncMock(return_value=None)),
        patch(
            "worker.strategy.regime.compute_indicators",
            return_value={"adx": 30.0, "atr_ratio": 1.0},
        ),
        patch(
            "worker.strategy.regime.compute_regime_indicators",
            return_value={"ema200_slope": 0.01},
        ),
        patch("worker.strategy.regime_state.save_state", new=AsyncMock()) as mock_save_state,
        patch("worker.strategy.regime_state.save_snapshot", new=AsyncMock()) as mock_save_snap,
    ):
        resolved, conflicts = await check_mtf_alignment([lower], "scalping", buf)

    assert resolved[0].mtf_aligned is True
    assert conflicts == {}
    mock_save_state.assert_not_awaited()
    mock_save_snap.assert_not_awaited()


async def test_cycle_aborts_on_all_symbols_mtf_conflict() -> None:
    """run_cycle persists MTF snapshots and aborts with MTF_CONFLICT_CANCELLED if all conflict."""
    from worker.cycle import run_cycle

    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    lower = _make_classification(symbol="ETHUSD", regime="TRENDING", direction="UP")
    upper = _make_classification(symbol="ETHUSD", mode="swing", regime="RANGING", direction="FLAT")
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=_dummy_1h_candles())

    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch(
            "worker.cycle.get_cached_gate",
            new=AsyncMock(return_value={"passed": True, "indicators": {}}),
        ),
        patch("worker.cycle.get_default_buffer", return_value=mock_buf),
        patch("worker.cycle.classify_regime", new=AsyncMock(return_value=lower)),
        patch("worker.strategy.mtf_resolver.classify_regime", new=AsyncMock(return_value=upper)),
        patch("worker.cycle.save_state", new=AsyncMock(return_value=None)),
        patch("worker.cycle.save_snapshot", new=AsyncMock(return_value=None)) as mock_snap,
        patch("worker.cycle.detect_structure", return_value=make_long_structure()),
        patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None)),
    ):
        await run_cycle("scalping")

    assert mock_snap.await_count == 3
    first_saved = mock_snap.await_args_list[0].args[0]
    assert first_saved.upper_tf_regime == "RANGING"
    assert first_saved.mtf_aligned is False

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    aborts = [entry for entry in logs if entry.get("event") == "cycle_aborted"]
    assert len(aborts) == 1
    assert aborts[0]["reason_code"] == ReasonCode.MTF_CONFLICT_CANCELLED.value
    assert not any(entry.get("event") == "cycle_complete" for entry in logs)


async def test_cycle_proceeds_if_some_symbols_aligned() -> None:
    """When some symbols align and others conflict, cycle persists all and completes."""
    from worker.cycle import run_cycle

    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    btc = _make_classification(symbol="BTCUSD", regime="TRENDING", direction="UP")
    eth = _make_classification(symbol="ETHUSD", regime="TRENDING", direction="UP")
    paxg = _make_classification(symbol="PAXGUSD", regime="TRENDING", direction="UP")
    upper_conflict = _make_classification(
        symbol="BTCUSD", mode="swing", regime="RANGING", direction="FLAT"
    )
    upper_aligned = _make_classification(
        symbol="ETHUSD", mode="swing", regime="TRENDING", direction="UP"
    )
    mock_buf = MagicMock(spec=CandleBuffer)
    mock_buf.get_candles = MagicMock(return_value=_dummy_1h_candles())

    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch(
            "worker.cycle.get_cached_gate",
            new=AsyncMock(return_value={"passed": True, "indicators": {}}),
        ),
        patch("worker.cycle.get_default_buffer", return_value=mock_buf),
        patch("worker.cycle.classify_regime", new=AsyncMock(side_effect=[btc, eth, paxg])),
        patch(
            "worker.strategy.mtf_resolver.classify_regime",
            new=AsyncMock(side_effect=[upper_conflict, upper_aligned, upper_conflict]),
        ),
        patch("worker.cycle.save_state", new=AsyncMock(return_value=None)),
        patch("worker.cycle.save_snapshot", new=AsyncMock(return_value=None)) as mock_snap,
        patch("worker.cycle.detect_structure", return_value=make_long_structure()),
        patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None)),
    ):
        await run_cycle("scalping")

    assert mock_snap.await_count == 3
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    mtf_logs = [e for e in logs if e.get("event") == "cycle_stage" and e.get("stage") == "mtf"]
    assert len(mtf_logs) == 1
    assert mtf_logs[0]["aligned_symbols"] == ["ETHUSD"]
    assert mtf_logs[0]["conflicted_symbols"] == ["BTCUSD", "PAXGUSD"]
    assert logs[-1]["event"] == "cycle_complete"
