"""Unit tests for Task 9.1c-ii-b 1-node risk-only LangGraph DAG."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

import pytest

from worker.advisory.graph import AdvisoryGraphState, build_risk_only_graph
from worker.advisory.prompts import RISK_SYSTEM_PROMPT
from worker.risk.models import PositionIntent

pytestmark = pytest.mark.unit


def _intent() -> PositionIntent:
    return PositionIntent(
        symbol="ETHUSD",
        mode="intraday",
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


def test_build_risk_only_graph_returns_compiled() -> None:
    """Risk-only compiled graph includes input, risk, finalize and excludes bull/bear."""

    async def _noop(_sys: str, _usr: str) -> str:
        return "{}"

    compiled = build_risk_only_graph(_noop)
    assert hasattr(compiled, "ainvoke")
    nodes = set(compiled.nodes.keys())
    assert {"input", "risk", "finalize"}.issubset(nodes)
    assert "bull" not in nodes
    assert "bear" not in nodes


async def test_risk_only_graph_order_and_skips_bull_bear() -> None:
    """1-node graph invokes llm_fn exactly once with RISK_SYSTEM_PROMPT and <TRADE_DATA>."""
    calls: list[tuple[str, str]] = []

    async def _single_llm(sys_prompt: str, user_prompt: str) -> str:
        calls.append((sys_prompt, user_prompt))
        return json.dumps(
            {
                "decision": "TRADE",
                "summary": "Intraday risk acceptable",
                "risk_note": "Monitor liquidity",
                "confidence": 0.72,
            }
        )

    compiled = build_risk_only_graph(_single_llm)
    state = await compiled.ainvoke({"intent": _intent()})

    assert len(calls) == 1
    assert calls[0][0] == RISK_SYSTEM_PROMPT
    assert "<TRADE_DATA>" in calls[0][1]
    assert state.get("bull_response") is None
    assert state.get("bear_response") is None
    assert state.get("error") is None


async def test_risk_only_parses_valid_json() -> None:
    """Risk-only node extracts structured parsed_risk dictionary cleanly."""

    async def _llm(_sys: str, _usr: str) -> str:
        return json.dumps(
            {
                "decision": "NO_TRADE",
                "summary": "Stretched",
                "risk_note": "High funding",
                "confidence": 0.4,
            }
        )

    state = await build_risk_only_graph(_llm).ainvoke({"intent": _intent()})
    assert state["parsed_risk"] == {
        "decision": "NO_TRADE",
        "summary": "Stretched",
        "risk_note": "High funding",
        "confidence": 0.4,
    }
    assert state["error"] is None


async def test_risk_only_handles_malformed_json() -> None:
    """Unparseable risk response sets error='parse_failed' cleanly."""

    async def _bad(_sys: str, _usr: str) -> str:
        return "cannot parse without json object"

    state = await build_risk_only_graph(_bad).ainvoke({"intent": _intent()})
    assert state["error"] == "parse_failed"
    assert state["parsed_risk"] is None
    assert state["risk_response"] == "cannot parse without json object"


async def test_risk_only_llm_advisory_assembly_uses_skipped_text() -> None:
    """Intraday risk-only assembly marks bull_view/bear_view as skipped intraday risk-only."""
    from worker.advisory.llm_advisory import assemble_advisory_from_state

    async def _llm(_sys: str, _usr: str) -> str:
        return json.dumps(
            {"decision": "TRADE", "summary": "OK", "risk_note": "Watch stop", "confidence": 0.8}
        )

    state = await build_risk_only_graph(_llm).ainvoke({"intent": _intent()})
    adv = assemble_advisory_from_state(
        cast("AdvisoryGraphState", state), _intent(), provider_name="ollama"
    )
    assert adv is not None
    assert adv.provider == "ollama"
    assert adv.bull_view == "Skipped (intraday risk-only mode)."
    assert adv.bear_view == "Skipped (intraday risk-only mode)."
