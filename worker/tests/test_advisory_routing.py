"""Unit tests for Task 9.1b-ii _stage_advisory routing and timeout/fallback guards."""

from __future__ import annotations

import asyncio
import io
import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from shared.logging_config import configure_logging
from shared.schemas.advisory import Advisory
from shared.schemas.aliases import Mode
from worker.cycle import _stage_advisory
from worker.risk.models import PortfolioRiskState, PositionIntent

pytestmark = pytest.mark.unit


def _parse_logs(buf: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buf.getvalue().strip().splitlines() if line.strip()]


def _intent(mode: Mode = "intraday", symbol: str = "ETHUSD") -> PositionIntent:
    return PositionIntent(
        symbol=symbol,
        mode=mode,
        side="LONG",
        qty=2,
        entry_price_usd=Decimal("3000"),
        sl_price_usd=Decimal("2940"),
        tp_price_usd=Decimal("3120"),
        sl_distance_pct=Decimal("0.02"),
        tp_distance_pct=Decimal("0.04"),
        position_notional_inr=Decimal("5100"),
        risk_amount_inr=Decimal("102"),
        leverage=Decimal("0.51"),
        kelly_fraction_used=Decimal("0.175"),
        config_version="v1",
        ts_utc=datetime(2026, 12, 8, 4, 0, tzinfo=UTC),
    )


def _risk_state() -> PortfolioRiskState:
    return PortfolioRiskState(
        starting_equity_inr=Decimal("10000"),
        current_equity_inr=Decimal("10000"),
        peak_equity_inr=Decimal("10000"),
        cumulative_pnl_inr=Decimal("0"),
        daily_pnl_inr=Decimal("0"),
        weekly_pnl_inr=Decimal("0"),
        cumulative_dd_pct=Decimal("0"),
        daily_dd_pct=Decimal("0"),
        weekly_dd_pct=Decimal("0"),
        computed_at=datetime(2026, 12, 8, 4, 0, tzinfo=UTC),
    )


def _llm_advisory(mode: Mode = "intraday", symbol: str = "ETHUSD") -> Advisory:
    return Advisory(
        symbol=symbol,
        mode=mode,
        decision="TRADE",
        bull_view="LLM bull view",
        bear_view="LLM bear view",
        risk_note="LLM risk note",
        summary="LLM summary (LLM confidence: 0.80)",
        provider="openrouter",
        prompt_version="p1",
        fallback_used=False,
        config_version="v1",
        ts_utc=datetime(2026, 12, 8, 4, 0, tzinfo=UTC),
    )


async def test_scalping_always_uses_template(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scalping always skips LLM even when OPENROUTER_API_KEY is configured."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    with (
        patch("worker.cycle.OpenRouterClient") as mock_client_cls,
        patch("worker.cycle.generate_llm_advisory", AsyncMock()) as mock_gen,
        patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
    ):
        advisories = await _stage_advisory(
            "scalping", [_intent("scalping")], risk_state=_risk_state()
        )

    assert len(advisories) == 1
    assert advisories[0].provider == "deterministic_template"
    assert advisories[0].fallback_used is True
    mock_client_cls.assert_not_called()
    mock_gen.assert_not_awaited()
    mock_save.assert_awaited_once()


async def test_intraday_uses_llm_when_key_present(monkeypatch: pytest.MonkeyPatch) -> None:
    """Intraday invokes generate_llm_advisory, logs llm_call, saves row, and closes client."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "")
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_client = MagicMock()
    mock_client.provider_name = "openrouter"
    mock_client.aclose = AsyncMock()
    llm_adv = _llm_advisory("intraday")

    with (
        patch("worker.cycle.OpenRouterClient", return_value=mock_client),
        patch("worker.cycle.check_and_increment_quota", AsyncMock(return_value=(True, "ok"))),
        patch("worker.cycle.generate_llm_advisory", AsyncMock(return_value=llm_adv)),
        patch("worker.cycle.on_llm_success", AsyncMock()),
        patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
    ):
        advisories = await _stage_advisory(
            "intraday", [_intent("intraday")], risk_state=_risk_state()
        )

    assert advisories == [llm_adv]
    mock_save.assert_awaited_once_with(llm_adv)
    mock_client.aclose.assert_awaited_once()
    llm_logs = [e for e in _parse_logs(buf) if e.get("event") == "llm_call"]
    assert len(llm_logs) == 1
    assert llm_logs[0]["provider"] == "openrouter"
    assert llm_logs[0]["prompt_version"] == "p1"


async def test_swing_uses_llm_when_key_present(monkeypatch: pytest.MonkeyPatch) -> None:
    """Swing routes through LangGraph+OpenRouter when key is present."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "")
    mock_client = MagicMock()
    mock_client.provider_name = "openrouter"
    mock_client.aclose = AsyncMock()
    llm_adv = _llm_advisory("swing")

    with (
        patch("worker.cycle.OpenRouterClient", return_value=mock_client),
        patch("worker.cycle.check_and_increment_quota", AsyncMock(return_value=(True, "ok"))),
        patch("worker.cycle.generate_llm_advisory", AsyncMock(return_value=llm_adv)),
        patch("worker.cycle.on_llm_success", AsyncMock()),
        patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
    ):
        advisories = await _stage_advisory("swing", [_intent("swing")], risk_state=_risk_state())

    assert len(advisories) == 1
    assert advisories[0].provider == "openrouter"
    mock_save.assert_awaited_once_with(llm_adv)
    mock_client.aclose.assert_awaited_once()


async def test_intraday_falls_back_when_llm_returns_none_or_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """None or unexpected exception from generate_llm_advisory falls back to template."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "")
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_client = MagicMock()
    mock_client.provider_name = "openrouter"
    mock_client.aclose = AsyncMock()

    for side_effect in ([None], RuntimeError("boom")):
        with (
            patch("worker.cycle.OpenRouterClient", return_value=mock_client),
            patch("worker.cycle.check_and_increment_quota", AsyncMock(return_value=(True, "ok"))),
            patch("worker.cycle.generate_llm_advisory", AsyncMock(side_effect=side_effect)),
            patch("worker.cycle.on_llm_failure", AsyncMock()),
            patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
        ):
            advisories = await _stage_advisory(
                "intraday", [_intent("intraday")], risk_state=_risk_state()
            )
        assert advisories[0].provider == "deterministic_template"
        assert advisories[0].fallback_used is True
        mock_save.assert_awaited_once()

    fallback_logs = [e for e in _parse_logs(buf) if e.get("event") == "advisory_llm_fallback"]
    assert len(fallback_logs) == 2


async def test_intraday_timeout_logs_llm_cycle_overrun(monkeypatch: pytest.MonkeyPatch) -> None:
    """Timeout during per-intent LLM budget emits LLM_CYCLE_OVERRUN and falls back cleanly."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "")
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_client = MagicMock()
    mock_client.provider_name = "openrouter"
    mock_client.aclose = AsyncMock()

    async def _slow_llm(**_kwargs: object) -> Advisory | None:
        await asyncio.sleep(5)
        return None

    with (
        patch("worker.cycle.OpenRouterClient", return_value=mock_client),
        patch("worker.cycle.check_and_increment_quota", AsyncMock(return_value=(True, "ok"))),
        patch("worker.cycle.generate_llm_advisory", side_effect=_slow_llm),
        patch("worker.cycle.on_llm_failure", AsyncMock()),
        patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
        patch(
            "worker.cycle.load_strategy_config",
            return_value=MagicMock(advisory=MagicMock(llm_budget_seconds=0.05)),
        ),
    ):
        advisories = await _stage_advisory(
            "intraday", [_intent("intraday")], risk_state=_risk_state()
        )

    assert advisories[0].provider == "deterministic_template"
    mock_save.assert_awaited_once()
    mock_client.aclose.assert_awaited_once()
    events = [e.get("event") for e in _parse_logs(buf)]
    assert "LLM_CYCLE_OVERRUN" in events


async def test_llm_missing_key_uses_template_at_debug_log_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing OPENROUTER_API_KEY and OLLAMA_HOST skips LLM quietly and saves template."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("OLLAMA_HOST", "")
    buf = io.StringIO()
    configure_logging(json_format=True, level=logging.INFO, stream=buf)

    with (
        patch("worker.cycle.OpenRouterClient") as mock_client_cls,
        patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
    ):
        advisories = await _stage_advisory("swing", [_intent("swing")], risk_state=_risk_state())

    assert advisories[0].provider == "deterministic_template"
    mock_client_cls.assert_not_called()
    mock_save.assert_awaited_once()
    assert not any(e.get("event") == "openrouter_key_missing" for e in _parse_logs(buf))
