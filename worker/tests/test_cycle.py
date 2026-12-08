"""Mocked unit tests for worker.cycle fail-closed cycle orchestrator."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import structlog

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.candle import Candle
from shared.schemas.strategy_signal import StrategySignal
from worker.cycle import run_cycle
from worker.execution.models import OrderResult
from worker.main import make_cycle_fn
from worker.risk.models import HaltStateSnapshot, PortfolioRiskState, ProductInfo
from worker.strategy.regime import RegimeClassification
from worker.tests.conftest import make_long_structure


def _parse_json_logs(buf: io.StringIO) -> list[dict[str, object]]:
    """Parse newline-delimited JSON log entries from a StringIO buffer."""
    return [json.loads(line) for line in buf.getvalue().strip().splitlines() if line.strip()]


@contextmanager
def _gate_pass_context() -> Iterator[None]:
    """Patch gate, regime, structure, strategy, and eligibility stages cleanly."""
    mock_buf = MagicMock()
    sample_structure = make_long_structure()
    sample_candle = Candle(
        symbol="ETHUSD",
        timeframe="1h",
        ts_utc=sample_structure.ts_utc,
        open=3000.0,
        high=3010.0,
        low=2990.0,
        close=3005.0,
        volume=100.0,
    )
    mock_buf.get_candles = MagicMock(return_value=[sample_candle])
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
    with ExitStack() as stack:
        stack.enter_context(patch("worker.cycle.get_cached_gate", new=AsyncMock(return_value=None)))
        stack.enter_context(patch("worker.cycle.set_cached_gate", new=AsyncMock(return_value=None)))
        stack.enter_context(patch("worker.cycle.get_default_buffer", return_value=mock_buf))
        stack.enter_context(patch("worker.cycle.check_pre_trade_gate", return_value=(None, {})))
        stack.enter_context(
            patch("worker.cycle.classify_regime", new=AsyncMock(return_value=sample_regime))
        )
        stack.enter_context(
            patch(
                "worker.cycle.check_mtf_alignment",
                new=AsyncMock(return_value=([sample_regime], {})),
            )
        )
        stack.enter_context(patch("worker.cycle.save_state", new=AsyncMock(return_value=None)))
        stack.enter_context(patch("worker.cycle.save_snapshot", new=AsyncMock(return_value=None)))
        stack.enter_context(patch("worker.cycle.detect_structure", return_value=sample_structure))
        stack.enter_context(
            patch("worker.cycle.save_structure_snapshot", new=AsyncMock(return_value=None))
        )
        sample_signal = StrategySignal(
            signal="LONG",
            confidence=0.85,
            reason_code=None,
            strategy_mode="swing",
            config_version="v1",
            ts_utc=sample_structure.ts_utc,
        )
        stack.enter_context(patch("worker.cycle.get_strategy", return_value=MagicMock()))
        stack.enter_context(
            patch("worker.cycle.evaluate_with_guards", new=AsyncMock(return_value=sample_signal))
        )
        stack.enter_context(patch("worker.cycle.get_default_rest_client", return_value=None))
        stack.enter_context(patch.dict("os.environ", {"OPENROUTER_API_KEY": "", "OLLAMA_HOST": ""}))
        stack.enter_context(patch("worker.cycle.save_advisory", new=AsyncMock(return_value=None)))
        stack.enter_context(patch("worker.cycle.compute_indicators", return_value={"atr": 50.0}))
        stack.enter_context(
            patch("worker.cycle.auto_resume_check", new=AsyncMock(return_value=False))
        )
        stack.enter_context(
            patch(
                "worker.cycle.read_current_state",
                new=AsyncMock(
                    return_value=HaltStateSnapshot(
                        state="NORMAL",
                        trading_halted=False,
                        ts_utc=sample_structure.ts_utc,
                    )
                ),
            )
        )
        stack.enter_context(
            patch(
                "worker.cycle.compute_portfolio_risk_state",
                new=AsyncMock(
                    return_value=PortfolioRiskState(
                        starting_equity_inr=Decimal("10000"),
                        current_equity_inr=Decimal("10000"),
                        peak_equity_inr=Decimal("10000"),
                        cumulative_pnl_inr=Decimal("0"),
                        daily_pnl_inr=Decimal("0"),
                        weekly_pnl_inr=Decimal("0"),
                        cumulative_dd_pct=Decimal("0"),
                        daily_dd_pct=Decimal("0"),
                        weekly_dd_pct=Decimal("0"),
                        computed_at=sample_structure.ts_utc,
                    )
                ),
            )
        )
        stack.enter_context(
            patch.dict(
                "worker.cycle.PRODUCT_REGISTRY",
                {
                    "ETHUSD": ProductInfo(
                        product_id=1699,
                        symbol="ETHUSD",
                        contract_value=Decimal("0.01"),
                        min_trade_size=1,
                        tick_size=Decimal("0.1"),
                        max_leverage=Decimal("50"),
                    )
                },
            )
        )
        mock_order_result = OrderResult(
            client_order_id="a" * 32,
            broker_order_id=101,
            symbol="ETHUSD",
            side="LONG",
            qty=1,
            status="submitted",
            raw_state="open",
            submitted_at=sample_structure.ts_utc,
            error_detail=None,
        )
        mock_delta = MagicMock()
        mock_delta.place_bracket_order = AsyncMock(return_value=mock_order_result)
        stack.enter_context(patch("worker.cycle.get_default_delta_client", return_value=mock_delta))
        stack.enter_context(
            patch("worker.cycle.is_client_order_id_used", new=AsyncMock(return_value=False))
        )
        stack.enter_context(patch("worker.cycle.execute", new=AsyncMock(return_value="INSERT 0 1")))
        stack.enter_context(
            patch("worker.cycle.record_order_success", new=AsyncMock(return_value=None))
        )
        yield


async def test_cycle_aborts_if_halted() -> None:
    """Halted system_state aborts immediately with TRADING_HALTED and skips all 7 stages."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(
        return_value={"trading_halted": True, "halt_reason": ReasonCode.MANUAL_HALT}
    )

    with patch("worker.cycle.fetch_one", new=mock_fetch), _gate_pass_context():
        await run_cycle("scalping")

    logs = _parse_json_logs(buf)
    stages = [entry["stage"] for entry in logs if entry["event"] == "cycle_stage"]
    aborts = [entry for entry in logs if entry["event"] == "cycle_aborted"]

    assert stages == ["halt_check"]
    assert len(aborts) == 1
    assert aborts[0]["reason_code"] == ReasonCode.TRADING_HALTED
    assert aborts[0]["halt_reason"] == ReasonCode.MANUAL_HALT
    assert not any(entry["event"] == "cycle_complete" for entry in logs)


async def test_cycle_aborts_if_system_state_missing() -> None:
    """Missing singleton system_state row fails closed with TRADING_HALTED."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value=None)

    with patch("worker.cycle.fetch_one", new=mock_fetch):
        await run_cycle("intraday")

    logs = _parse_json_logs(buf)
    stages = [entry["stage"] for entry in logs if entry["event"] == "cycle_stage"]
    aborts = [entry for entry in logs if entry["event"] == "cycle_aborted"]

    assert stages == ["halt_check"]
    assert len(aborts) == 1
    assert aborts[0]["reason_code"] == ReasonCode.TRADING_HALTED
    assert aborts[0]["detail"] == "system_state_missing"


async def test_cycle_proceeds_if_not_halted() -> None:
    """Non-halted state runs halt_check followed by all 7 pipeline stages."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})

    with patch("worker.cycle.fetch_one", new=mock_fetch), _gate_pass_context():
        await run_cycle("swing")

    logs = _parse_json_logs(buf)
    stages = [entry["stage"] for entry in logs if entry["event"] == "cycle_stage"]

    assert stages == [
        "halt_check",
        "data",
        "gate",
        "regime",
        "mtf",
        "structure",
        "strategy",
        "eligibility",
        "sizing",
        "risk",
        "advisory",
        "execution",
    ]
    assert logs[-1]["event"] == "cycle_complete"


async def test_cycle_handles_db_error_gracefully() -> None:
    """Database failure during halt check logs cycle_error and does not crash."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(side_effect=RuntimeError("db_timeout"))

    with patch("worker.cycle.fetch_one", new=mock_fetch), _gate_pass_context():
        await run_cycle("scalping")

    logs = _parse_json_logs(buf)
    errors = [entry for entry in logs if entry["event"] == "cycle_error"]
    stages = [entry["stage"] for entry in logs if entry["event"] == "cycle_stage"]

    assert stages == ["halt_check"]
    assert len(errors) == 1
    assert errors[0]["error_type"] == "RuntimeError"
    assert errors[0]["outcome"] == "ABORT"
    assert not any(entry["event"] == "cycle_complete" for entry in logs)


async def test_cycle_handles_stage_error_gracefully() -> None:
    """Stage exception aborts remaining stages, logs cycle_error, and returns cleanly."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})

    with (
        patch("worker.cycle.fetch_one", new=mock_fetch),
        _gate_pass_context(),
        patch("worker.cycle._stage_structure", new=AsyncMock(side_effect=ValueError("bad_candle"))),
    ):
        await run_cycle("intraday")

    logs = _parse_json_logs(buf)
    stages = [entry["stage"] for entry in logs if entry["event"] == "cycle_stage"]
    errors = [entry for entry in logs if entry["event"] == "cycle_error"]

    assert stages == ["halt_check", "data", "gate", "regime", "mtf"]
    assert len(errors) == 1
    assert errors[0]["error_type"] == "ValueError"
    assert not any(entry["event"] == "cycle_complete" for entry in logs)


async def test_cycle_logs_trace_id() -> None:
    """All logs emitted during run_cycle carry the active contextvars trace_id."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})

    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(trace_id="trace_abc_123")
    try:
        with patch("worker.cycle.fetch_one", new=mock_fetch), _gate_pass_context():
            await run_cycle("swing")
    finally:
        structlog.contextvars.clear_contextvars()

    logs = _parse_json_logs(buf)
    assert len(logs) == 16
    assert all(entry.get("trace_id") == "trace_abc_123" for entry in logs)


async def test_cycle_logs_start_and_complete() -> None:
    """cycle_start opens the cycle and cycle_complete closes it on success."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_fetch = AsyncMock(return_value={"trading_halted": False, "halt_reason": None})

    with patch("worker.cycle.fetch_one", new=mock_fetch), _gate_pass_context():
        await run_cycle("scalping")

    logs = _parse_json_logs(buf)
    assert logs[0]["event"] == "cycle_start"
    assert logs[0]["mode"] == "scalping"
    assert "cycle_ts" in logs[0]
    assert logs[-1]["event"] == "cycle_complete"
    assert logs[-1]["outcome"] == "COMPLETE"


async def test_make_cycle_fn_delegates_to_run_cycle() -> None:
    """make_cycle_fn binds a 32-char trace_id, delegates to run_cycle, and clears contextvars."""
    seen_contexts: list[dict[str, object]] = []

    async def _fake_run_cycle(_mode: str) -> None:
        seen_contexts.append(dict(structlog.contextvars.get_contextvars()))

    with patch("worker.main.run_cycle", new=AsyncMock(side_effect=_fake_run_cycle)) as mock_run:
        await make_cycle_fn("scalping")()

    mock_run.assert_awaited_once_with("scalping")
    assert len(seen_contexts) == 1
    assert seen_contexts[0]["mode"] == "scalping"
    assert isinstance(seen_contexts[0]["trace_id"], str)
    assert len(seen_contexts[0]["trace_id"]) == 32
    assert structlog.contextvars.get_contextvars() == {}
