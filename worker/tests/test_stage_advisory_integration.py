"""Integration unit tests for Task 9.1c-ii-b _stage_advisory full matrix."""

from __future__ import annotations

import asyncio
import io
import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis as fake_aioredis
import httpx
import pytest

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.aliases import Mode
from worker.advisory.prompts import BULL_SYSTEM_PROMPT, RISK_SYSTEM_PROMPT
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
        ts_utc=datetime(2026, 12, 8, 5, 0, tzinfo=UTC),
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
        computed_at=datetime(2026, 12, 8, 5, 0, tzinfo=UTC),
    )


async def test_scalping_always_template_no_quota_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scalping bypasses LLM chain and never checks Redis quota."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")

    with (
        patch("worker.cycle.check_and_increment_quota", AsyncMock()) as mock_quota,
        patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
    ):
        advs = await _stage_advisory("scalping", [_intent("scalping")], risk_state=_risk_state())

    assert len(advs) == 1
    assert advs[0].provider == "deterministic_template"
    mock_quota.assert_not_awaited()
    mock_save.assert_awaited_once()


async def test_intraday_uses_risk_only_graph_and_calls_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Intraday runs 1-node risk-only graph (1 quota call) and skips bull/bear."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "")
    seen_prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_prompts.append(body["messages"][0]["content"])
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "decision": "TRADE",
                                    "summary": "Intraday ok",
                                    "risk_note": "Tight stop",
                                    "confidence": 0.77,
                                }
                            )
                        }
                    }
                ]
            },
        )

    from worker.advisory.openrouter import OpenRouterClient

    or_client = OpenRouterClient(
        api_key="test-or-key", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )

    with (
        patch("worker.cycle.OpenRouterClient", return_value=or_client),
        patch(
            "worker.cycle.check_and_increment_quota", AsyncMock(return_value=(True, "ok"))
        ) as mock_quota,
        patch("worker.cycle.on_llm_success", AsyncMock()) as mock_ok,
        patch("worker.cycle.save_advisory", AsyncMock()),
    ):
        advs = await _stage_advisory("intraday", [_intent("intraday")], risk_state=_risk_state())

    mock_quota.assert_awaited_once_with(calls=1)
    mock_ok.assert_awaited_once()
    assert len(seen_prompts) == 1
    assert seen_prompts[0] == RISK_SYSTEM_PROMPT
    assert advs[0].provider == "openrouter"
    assert advs[0].bull_view == "Skipped (intraday risk-only mode)."


async def test_swing_uses_full_graph_and_calls_3(monkeypatch: pytest.MonkeyPatch) -> None:
    """Swing runs 3-node graph (bull->bear->risk) and reserves calls=3."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "")
    seen_prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sys_p = body["messages"][0]["content"]
        seen_prompts.append(sys_p)
        reply = (
            json.dumps(
                {
                    "decision": "TRADE",
                    "summary": "Swing approved",
                    "risk_note": "Low DD",
                    "confidence": 0.85,
                }
            )
            if sys_p == RISK_SYSTEM_PROMPT
            else "Analyst view"
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    from worker.advisory.openrouter import OpenRouterClient

    or_client = OpenRouterClient(
        api_key="test-or-key", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )

    with (
        patch("worker.cycle.OpenRouterClient", return_value=or_client),
        patch(
            "worker.cycle.check_and_increment_quota", AsyncMock(return_value=(True, "ok"))
        ) as mock_quota,
        patch("worker.cycle.on_llm_success", AsyncMock()) as mock_ok,
        patch("worker.cycle.save_advisory", AsyncMock()),
    ):
        advs = await _stage_advisory("swing", [_intent("swing")], risk_state=_risk_state())

    mock_quota.assert_awaited_once_with(calls=3)
    mock_ok.assert_awaited_once()
    assert len(seen_prompts) == 3
    assert seen_prompts[0] == BULL_SYSTEM_PROMPT
    assert seen_prompts[2] == RISK_SYSTEM_PROMPT
    assert advs[0].provider == "openrouter"


async def test_quota_exceeded_and_redis_unavailable_use_template_without_llm_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither quota_exceeded nor redis_unavailable increments KILL_LLM_TIMEOUT failure counter."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "")
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_or = MagicMock(provider_name="openrouter", aclose=AsyncMock())

    for detail in ("daily_exceeded", "redis_unavailable"):
        with (
            patch("worker.cycle.OpenRouterClient", return_value=mock_or),
            patch(
                "worker.cycle.check_and_increment_quota",
                AsyncMock(return_value=(False, detail)),
            ),
            patch("worker.cycle.on_llm_failure", AsyncMock()) as mock_fail,
            patch("worker.cycle.generate_llm_advisory", AsyncMock()) as mock_gen,
            patch("worker.cycle.save_advisory", AsyncMock()),
        ):
            advs = await _stage_advisory("swing", [_intent("swing")], risk_state=_risk_state())

        assert advs[0].provider == "deterministic_template"
        mock_fail.assert_not_awaited()
        mock_gen.assert_not_awaited()

    events = [e.get("event") for e in _parse_logs(buf)]
    assert "LLM_QUOTA_EXCEEDED" in events
    assert "REDIS_UNAVAILABLE_quota" in events


async def test_llm_none_and_timeout_call_on_llm_failure_and_halt_at_2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Decision 2 Option A: timeout and provider failures increment counter and halt at 2."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "")
    fake_r = fake_aioredis.FakeRedis(decode_responses=True)
    mock_or = MagicMock(provider_name="openrouter", aclose=AsyncMock())

    async def _slow_llm(**_kwargs: Any) -> Any:
        await asyncio.sleep(5)
        return None

    with (
        patch("worker.advisory.health.transition_to_halted_auto", AsyncMock()) as mock_halt,
        patch("worker.advisory.failure_counter.get_redis", return_value=fake_r),
        patch("worker.cycle.OpenRouterClient", return_value=mock_or),
        patch("worker.cycle.check_and_increment_quota", AsyncMock(return_value=(True, "ok"))),
        patch("worker.cycle.save_advisory", AsyncMock()),
    ):
        # 1st failure: timeout (Decision 2: A) -> count=1, no halt yet
        with (
            patch("worker.cycle.generate_llm_advisory", side_effect=_slow_llm),
            patch(
                "worker.cycle.load_strategy_config",
                return_value=MagicMock(advisory=MagicMock(llm_budget_seconds=0.05)),
            ),
        ):
            adv1 = await _stage_advisory(
                "intraday", [_intent("intraday")], risk_state=_risk_state()
            )
        assert adv1[0].provider == "deterministic_template"
        mock_halt.assert_not_awaited()

        # 2nd consecutive failure: None -> count=2 -> HALTED_AUTO(KILL_LLM_TIMEOUT) + reset
        with patch("worker.cycle.generate_llm_advisory", AsyncMock(return_value=None)):
            adv2 = await _stage_advisory(
                "intraday", [_intent("intraday")], risk_state=_risk_state()
            )
        assert adv2[0].provider == "deterministic_template"
        mock_halt.assert_awaited_once_with(ReasonCode.KILL_LLM_TIMEOUT)

    await fake_r.aclose()


async def test_ollama_skipped_if_budget_below_45_and_not_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Omits Ollama when per_intent_timeout < 45 or OLLAMA_HOST unset, logging at DEBUG."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")
    buf = io.StringIO()
    configure_logging(json_format=True, level=logging.DEBUG, stream=buf)
    mock_or = MagicMock(provider_name="openrouter", aclose=AsyncMock())

    # Budget < 45 (4 intents in intraday 150s => 37.5s/intent) -> skip Ollama
    intents_4 = [_intent("intraday", sym) for sym in ("BTCUSD", "ETHUSD", "PAXGUSD", "SOLUSD")]
    with (
        patch("worker.cycle.OpenRouterClient", return_value=mock_or),
        patch("worker.cycle.OllamaClient") as mock_ollama_cls,
        patch("worker.cycle.check_and_increment_quota", AsyncMock(return_value=(False, "daily"))),
        patch("worker.cycle.save_advisory", AsyncMock()),
    ):
        await _stage_advisory("intraday", intents_4, risk_state=_risk_state())
    mock_ollama_cls.assert_not_called()
    assert any(e.get("event") == "ollama_skipped_budget" for e in _parse_logs(buf))

    # OLLAMA_HOST="" -> ollama_not_configured
    buf.seek(0)
    buf.truncate(0)
    monkeypatch.setenv("OLLAMA_HOST", "")
    with (
        patch("worker.cycle.OpenRouterClient", return_value=mock_or),
        patch("worker.cycle.OllamaClient") as mock_ollama_cls_2,
        patch("worker.cycle.check_and_increment_quota", AsyncMock(return_value=(False, "daily"))),
        patch("worker.cycle.save_advisory", AsyncMock()),
    ):
        await _stage_advisory("intraday", [_intent("intraday")], risk_state=_risk_state())
    mock_ollama_cls_2.assert_not_called()
    assert any(e.get("event") == "ollama_not_configured" for e in _parse_logs(buf))


async def test_advisory_provider_attribution_ollama_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When OpenRouter fails and Ollama succeeds in ChainedLLMClient, Advisory.provider='ollama'."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")

    def bad_or(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    def ok_ollama(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "decision": "TRADE",
                            "summary": "Ollama reviewed intraday",
                            "risk_note": "Low risk",
                            "confidence": 0.74,
                        }
                    ),
                }
            },
        )

    from worker.advisory.ollama import OllamaClient
    from worker.advisory.openrouter import OpenRouterClient

    or_client = OpenRouterClient(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(bad_or)),
    )
    ol_client = OllamaClient(
        host="http://localhost:11434",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(ok_ollama)),
        num_predict=200,
    )

    with (
        patch("worker.cycle.OpenRouterClient", return_value=or_client),
        patch("worker.cycle.OllamaClient", return_value=ol_client) as mock_ol_cls,
        patch("worker.cycle.check_and_increment_quota", AsyncMock(return_value=(True, "ok"))),
        patch("worker.cycle.on_llm_success", AsyncMock()) as mock_ok,
        patch("worker.cycle.on_llm_failure", AsyncMock()) as mock_fail,
        patch("worker.cycle.save_advisory", AsyncMock()) as mock_save,
    ):
        advs = await _stage_advisory("intraday", [_intent("intraday")], risk_state=_risk_state())

    mock_ol_cls.assert_called_once_with(num_predict=200)
    assert len(advs) == 1
    assert advs[0].provider == "ollama"
    assert advs[0].fallback_used is False
    mock_ok.assert_awaited_once()
    mock_fail.assert_not_awaited()
    mock_save.assert_awaited_once_with(advs[0])
