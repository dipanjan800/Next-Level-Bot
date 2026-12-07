"""Unit tests for Task 6.1 three-layer regime classifier, hysteresis, and audit persistence."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.candle import Candle
from shared.schemas.config_loader import load_strategy_config
from worker.cycle import run_cycle
from worker.gates.indicators import MIN_CANDLES_FOR_REGIME, compute_regime_indicators
from worker.strategy.regime import RegimeClassification, classify_regime
from worker.strategy.regime_state import get_previous_state, save_snapshot, save_state


def _candles(count: int = 230, step_pct: float = 0.002) -> list[Candle]:
    """Generate ordered synthetic candles with controllable trend slope."""
    start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    price = 100.0
    out: list[Candle] = []
    for idx in range(count):
        price = price * (1.0 + step_pct)
        out.append(
            Candle(
                symbol="ETHUSD",
                timeframe="15m",
                ts_utc=start + timedelta(minutes=15 * idx),
                open=price * 0.999,
                high=price * 1.003,
                low=price * 0.997,
                close=price,
                volume=100.0,
            )
        )
    return out


async def test_hysteresis_entry_at_adx_gt_25() -> None:
    """INACTIVE requires strict ADX > 25 to enter TRENDING; 25.0 stays deadband."""
    cfg = load_strategy_config("intraday")
    bars = _candles()
    with patch("worker.strategy.regime.get_previous_state", new=AsyncMock(return_value=None)):
        with (
            patch(
                "worker.strategy.regime.compute_indicators",
                return_value={"adx": 25.0, "atr_ratio": 1.0},
            ),
            patch(
                "worker.strategy.regime.compute_regime_indicators",
                return_value={"ema200_slope": 0.01},
            ),
        ):
            at_boundary = await classify_regime("ETHUSD", "15m", cfg, candles=bars)
        with (
            patch(
                "worker.strategy.regime.compute_indicators",
                return_value={"adx": 25.1, "atr_ratio": 1.0},
            ),
            patch(
                "worker.strategy.regime.compute_regime_indicators",
                return_value={"ema200_slope": 0.01},
            ),
        ):
            entered = await classify_regime("ETHUSD", "15m", cfg, candles=bars)

    assert at_boundary.regime == "NO_TRADE_ZONE"
    assert at_boundary.hysteresis_state == "TREND_INACTIVE"
    assert entered.regime == "TRENDING"
    assert entered.hysteresis_state == "TREND_ACTIVE"
    assert entered.direction == "UP"


async def test_hysteresis_hold_at_adx_ge_20() -> None:
    """Previously ACTIVE trend holds TRENDING when ADX is at or above exit=20."""
    cfg = load_strategy_config("intraday")
    bars = _candles()
    prev = {"regime": "TRENDING", "hysteresis_state": "TREND_ACTIVE"}
    with (
        patch("worker.strategy.regime.get_previous_state", new=AsyncMock(return_value=prev)),
        patch(
            "worker.strategy.regime.compute_indicators",
            return_value={"adx": 20.0, "atr_ratio": 1.0},
        ),
        patch(
            "worker.strategy.regime.compute_regime_indicators",
            return_value={"ema200_slope": -0.01},
        ),
    ):
        result = await classify_regime("ETHUSD", "15m", cfg, candles=bars)

    assert result.regime == "TRENDING"
    assert result.hysteresis_state == "TREND_ACTIVE"
    assert result.direction == "DOWN"


async def test_hysteresis_exit_at_adx_lt_20() -> None:
    """Previously ACTIVE trend exits to INACTIVE RANGING when strict ADX < 20."""
    cfg = load_strategy_config("intraday")
    bars = _candles()
    prev = {"regime": "TRENDING", "hysteresis_state": "TREND_ACTIVE"}
    with (
        patch("worker.strategy.regime.get_previous_state", new=AsyncMock(return_value=prev)),
        patch(
            "worker.strategy.regime.compute_indicators",
            return_value={"adx": 19.9, "atr_ratio": 1.0},
        ),
        patch(
            "worker.strategy.regime.compute_regime_indicators",
            return_value={"ema200_slope": 0.01},
        ),
    ):
        result = await classify_regime("ETHUSD", "15m", cfg, candles=bars)

    assert result.regime == "RANGING"
    assert result.hysteresis_state == "TREND_INACTIVE"


async def test_deadband_returns_no_trade_zone() -> None:
    """INACTIVE with 20 <= ADX <= 25 returns NO_TRADE_ZONE; ADX < 20 returns RANGING."""
    cfg = load_strategy_config("intraday")
    bars = _candles()
    with patch("worker.strategy.regime.get_previous_state", new=AsyncMock(return_value=None)):
        with (
            patch(
                "worker.strategy.regime.compute_indicators",
                return_value={"adx": 22.0, "atr_ratio": 1.0},
            ),
            patch(
                "worker.strategy.regime.compute_regime_indicators",
                return_value={"ema200_slope": 0.01},
            ),
        ):
            deadband = await classify_regime("ETHUSD", "15m", cfg, candles=bars)
        with (
            patch(
                "worker.strategy.regime.compute_indicators",
                return_value={"adx": 19.5, "atr_ratio": 1.0},
            ),
            patch(
                "worker.strategy.regime.compute_regime_indicators",
                return_value={"ema200_slope": 0.01},
            ),
        ):
            ranging = await classify_regime("ETHUSD", "15m", cfg, candles=bars)

    assert deadband.regime == "NO_TRADE_ZONE"
    assert deadband.hysteresis_state == "TREND_INACTIVE"
    assert ranging.regime == "RANGING"
    assert ranging.hysteresis_state == "TREND_INACTIVE"


async def test_active_with_flat_direction_returns_no_trade_zone() -> None:
    """TREND_ACTIVE combined with FLAT EMA200 slope overrides regime to NO_TRADE_ZONE."""
    cfg = load_strategy_config("intraday")
    bars = _candles()
    prev = {"regime": "TRENDING", "hysteresis_state": "TREND_ACTIVE"}
    with (
        patch("worker.strategy.regime.get_previous_state", new=AsyncMock(return_value=prev)),
        patch(
            "worker.strategy.regime.compute_indicators",
            return_value={"adx": 30.0, "atr_ratio": 1.0},
        ),
        patch(
            "worker.strategy.regime.compute_regime_indicators",
            return_value={"ema200_slope": 0.001},
        ),
    ):
        result = await classify_regime("ETHUSD", "15m", cfg, candles=bars)

    assert result.direction == "FLAT"
    assert result.hysteresis_state == "TREND_ACTIVE"
    assert result.regime == "NO_TRADE_ZONE"


async def test_atr_high_vol_overrides_all() -> None:
    """Layer 1 atr_ratio > atr_high_vol_threshold overrides ADX trend to HIGH_VOLATILITY."""
    cfg = load_strategy_config("intraday")
    bars = _candles()
    prev = {"regime": "TRENDING", "hysteresis_state": "TREND_ACTIVE"}
    with (
        patch("worker.strategy.regime.get_previous_state", new=AsyncMock(return_value=prev)),
        patch(
            "worker.strategy.regime.compute_indicators",
            return_value={"adx": 35.0, "atr_ratio": 1.6},
        ),
        patch(
            "worker.strategy.regime.compute_regime_indicators",
            return_value={"ema200_slope": 0.02},
        ),
    ):
        result = await classify_regime("ETHUSD", "15m", cfg, candles=bars)

    assert result.regime == "HIGH_VOLATILITY"


async def test_insufficient_candles_returns_no_trade_zone() -> None:
    """Fewer than MIN_CANDLES_FOR_REGIME (211) candles fail closed to NO_TRADE_ZONE."""
    cfg = load_strategy_config("intraday")
    short_bars = _candles(count=MIN_CANDLES_FOR_REGIME - 1)
    assert compute_regime_indicators(short_bars) is None

    result = await classify_regime("ETHUSD", "15m", cfg, candles=short_bars)
    assert result.regime == "NO_TRADE_ZONE"
    assert result.direction == "FLAT"
    assert result.hysteresis_state == "TREND_INACTIVE"


async def test_direction_up_down_flat() -> None:
    """EMA200 slope classifies UP, DOWN, and FLAT against YAML threshold 0.005."""
    cfg = load_strategy_config("intraday")
    up_bars = _candles(count=230, step_pct=0.003)
    down_bars = _candles(count=230, step_pct=-0.003)
    flat_bars = _candles(count=230, step_pct=0.0)

    assert (compute_regime_indicators(up_bars) or {})["ema200_slope"] > 0.005
    assert (compute_regime_indicators(down_bars) or {})["ema200_slope"] < -0.005
    assert abs((compute_regime_indicators(flat_bars) or {})["ema200_slope"]) <= 0.005

    with patch("worker.strategy.regime.get_previous_state", new=AsyncMock(return_value=None)):
        with (
            patch(
                "worker.strategy.regime.compute_indicators",
                return_value={"adx": 30.0, "atr_ratio": 1.0},
            ),
            patch(
                "worker.strategy.regime.compute_regime_indicators",
                return_value={"ema200_slope": 0.01},
            ),
        ):
            res_up = await classify_regime("ETHUSD", "15m", cfg, candles=up_bars)
        with (
            patch(
                "worker.strategy.regime.compute_indicators",
                return_value={"adx": 30.0, "atr_ratio": 1.0},
            ),
            patch(
                "worker.strategy.regime.compute_regime_indicators",
                return_value={"ema200_slope": -0.01},
            ),
        ):
            res_down = await classify_regime("ETHUSD", "15m", cfg, candles=down_bars)
        with (
            patch(
                "worker.strategy.regime.compute_indicators",
                return_value={"adx": 30.0, "atr_ratio": 1.0},
            ),
            patch(
                "worker.strategy.regime.compute_regime_indicators",
                return_value={"ema200_slope": 0.0},
            ),
        ):
            res_flat = await classify_regime("ETHUSD", "15m", cfg, candles=flat_bars)

    assert res_up.direction == "UP"
    assert res_down.direction == "DOWN"
    assert res_flat.direction == "FLAT"


async def test_previous_state_from_redis() -> None:
    """Fresh Redis regime_state entry is returned without touching PostgreSQL."""
    mock_redis = MagicMock()
    fresh_payload = {
        "regime": "TRENDING",
        "hysteresis_state": "TREND_ACTIVE",
        "updated_at": datetime.now(UTC).isoformat(),
    }
    mock_redis.get = AsyncMock(return_value=json.dumps(fresh_payload))

    with patch("worker.strategy.regime_state.fetch_one", new=AsyncMock()) as mock_pg:
        state = await get_previous_state("ETHUSD", "15m", redis_client=mock_redis)

    assert state is not None
    assert state["hysteresis_state"] == "TREND_ACTIVE"
    mock_pg.assert_not_awaited()


async def test_previous_state_from_pg_fallback() -> None:
    """Redis miss falls back to latest non-stale PostgreSQL regime_snapshots row."""
    mock_redis = MagicMock()
    mock_redis.get = AsyncMock(return_value=None)
    pg_row = {
        "regime": "TRENDING",
        "hysteresis_state": "TREND_ACTIVE",
        "ts_utc": datetime.now(UTC) - timedelta(minutes=15),
    }

    with patch("worker.strategy.regime_state.fetch_one", new=AsyncMock(return_value=pg_row)) as pg:
        state = await get_previous_state("ETHUSD", "15m", redis_client=mock_redis)

    assert state == {"regime": "TRENDING", "hysteresis_state": "TREND_ACTIVE"}
    pg.assert_awaited_once()


async def test_stale_state_ignored() -> None:
    """State older than REGIME_STATE_STALENESS_HOURS (24h) is ignored and returns None."""
    mock_redis = MagicMock()
    stale_ts = (datetime.now(UTC) - timedelta(hours=25)).isoformat()
    mock_redis.get = AsyncMock(
        return_value=json.dumps(
            {"regime": "TRENDING", "hysteresis_state": "TREND_ACTIVE", "updated_at": stale_ts}
        )
    )
    assert await get_previous_state("ETHUSD", "15m", redis_client=mock_redis) is None

    mock_redis.get = AsyncMock(return_value=None)
    stale_pg = {
        "regime": "TRENDING",
        "hysteresis_state": "TREND_ACTIVE",
        "ts_utc": datetime.now(UTC) - timedelta(hours=25),
    }
    with patch("worker.strategy.regime_state.fetch_one", new=AsyncMock(return_value=stale_pg)):
        assert await get_previous_state("ETHUSD", "15m", redis_client=mock_redis) is None


async def test_save_state_and_save_snapshot_inserts_row() -> None:
    """save_state sets Redis without TTL; save_snapshot inserts into regime_snapshots."""
    cfg = load_strategy_config("intraday")
    classification = RegimeClassification(
        symbol="ETHUSD",
        mode="intraday",
        regime="TRENDING",
        direction="UP",
        adx_value=28.456,
        atr_ratio=1.1,
        ema200_slope=0.012,
        hysteresis_state="TREND_ACTIVE",
        upper_tf_regime="TRENDING",
        mtf_aligned=True,
    )
    mock_redis = MagicMock()
    mock_redis.set = AsyncMock(return_value=True)
    await save_state(
        "ETHUSD",
        "15m",
        {"regime": "TRENDING", "hysteresis_state": "TREND_ACTIVE"},
        redis_client=mock_redis,
    )
    mock_redis.set.assert_awaited_once()
    assert mock_redis.set.call_args.kwargs == {}

    with patch(
        "worker.strategy.regime_state.execute", new=AsyncMock(return_value="INSERT 0 1")
    ) as ex:
        await save_snapshot(classification, cfg)

    ex.assert_awaited_once()
    args = ex.call_args.args
    assert "INSERT INTO regime_snapshots" in args[0]
    assert args[1] == "ETHUSD"
    assert args[2] == "intraday"
    assert args[3] == "TRENDING"
    assert args[4] == 28.46
    assert args[5] == "TREND_ACTIVE"
    assert args[6] == "TRENDING"
    assert args[7] is True
    assert args[8] == "v1"


async def test_save_snapshot_db_error_does_not_raise() -> None:
    """DB failure during save_snapshot logs WARNING and does not raise."""
    cfg = load_strategy_config("intraday")
    classification = RegimeClassification(
        symbol="ETHUSD",
        mode="intraday",
        regime="RANGING",
        direction="FLAT",
        adx_value=15.0,
        atr_ratio=0.9,
        ema200_slope=0.0,
        hysteresis_state="TREND_INACTIVE",
        mtf_aligned=True,
    )
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)

    with patch(
        "worker.strategy.regime_state.execute",
        new=AsyncMock(side_effect=RuntimeError("db_down")),
    ):
        await save_snapshot(classification, cfg)

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(
        entry.get("event") == "regime_snapshot_write_failed" and entry.get("level") == "warning"
        for entry in logs
    )


async def test_cycle_aborts_on_all_no_trade_zone() -> None:
    """run_cycle aborts with REGIME_NO_TRADE when every gate-passed symbol is NO_TRADE_ZONE."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})
    no_trade = RegimeClassification(
        symbol="ETHUSD",
        mode="scalping",
        regime="NO_TRADE_ZONE",
        direction="FLAT",
        adx_value=22.0,
        atr_ratio=1.0,
        ema200_slope=0.001,
        hysteresis_state="TREND_INACTIVE",
        mtf_aligned=True,
    )
    mock_buf = MagicMock()
    mock_buf.get_candles = MagicMock(return_value=_candles())

    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        patch(
            "worker.cycle.get_cached_gate",
            new=AsyncMock(return_value={"passed": True, "indicators": {}}),
        ),
        patch("worker.cycle.get_default_buffer", return_value=mock_buf),
        patch("worker.cycle.classify_regime", new=AsyncMock(return_value=no_trade)),
        patch("worker.cycle.save_state", new=AsyncMock(return_value=None)),
        patch("worker.cycle.save_snapshot", new=AsyncMock(return_value=None)),
    ):
        await run_cycle("scalping")

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    aborts = [entry for entry in logs if entry.get("event") == "cycle_aborted"]
    assert len(aborts) == 1
    assert aborts[0]["reason_code"] == ReasonCode.REGIME_NO_TRADE.value
    assert not any(entry.get("event") == "cycle_complete" for entry in logs)
