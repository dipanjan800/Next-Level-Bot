"""Sequential LangGraph advisory DAG (input -> bull -> bear -> risk -> finalize)."""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from shared.schemas.structure import StructureState
from worker.advisory.prompts import (
    BEAR_SYSTEM_PROMPT,
    BULL_SYSTEM_PROMPT,
    RISK_SYSTEM_PROMPT,
    build_facts_prompt,
)
from worker.risk.models import EligibleSignal, PortfolioRiskState, PositionIntent
from worker.strategy.regime import RegimeClassification

__all__ = [
    "AdvisoryGraphState",
    "LlmFn",
    "build_graph",
    "build_risk_only_graph",
    "parse_risk_json",
]

LlmFn = Callable[[str, str], Awaitable[str]]

_FENCE_PATTERN = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


class AdvisoryGraphState(TypedDict, total=False):
    """Typed state passed sequentially across LangGraph advisory nodes."""

    intent: PositionIntent
    regime: RegimeClassification | None
    structure: StructureState | None
    eligible: EligibleSignal | None
    risk_state: PortfolioRiskState | None
    facts_prompt: str
    bull_response: str | None
    bear_response: str | None
    risk_response: str | None
    parsed_risk: dict[str, Any] | None
    error: str | None


def _try_json_dict(candidate: str) -> dict[str, Any] | None:
    """Attempt json.loads and return dict only when parsed object is a JSON mapping."""
    try:
        loaded = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    if isinstance(loaded, dict):
        return loaded
    return None


def parse_risk_json(raw_text: str) -> dict[str, Any] | None:
    """Parse structured JSON from risk node with markdown-fence and regex/raw_decode fallback."""
    stripped = raw_text.strip()
    if not stripped:
        return None

    direct = _try_json_dict(stripped)
    if direct is not None:
        return direct

    for fence_match in _FENCE_PATTERN.finditer(stripped):
        fenced = _try_json_dict(fence_match.group(1).strip())
        if fenced is not None:
            return fenced

    decoder = json.JSONDecoder()
    for brace_match in re.finditer(r"\{", stripped):
        try:
            obj, _ = decoder.raw_decode(stripped, brace_match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj

    return None


def _make_input_node(state: AdvisoryGraphState) -> dict[str, Any]:
    """Assemble <TRADE_DATA> prompt from state for downstream advisory nodes."""
    facts = build_facts_prompt(
        intent=state["intent"],
        regime=state.get("regime"),
        structure=state.get("structure"),
        eligible=state.get("eligible"),
        risk_state=state.get("risk_state"),
    )
    return {"facts_prompt": facts}


def _finalize_node(state: AdvisoryGraphState) -> dict[str, Any]:
    _ = state
    return {}


def build_graph(
    llm_fn: LlmFn,
) -> CompiledStateGraph[AdvisoryGraphState, None, AdvisoryGraphState, AdvisoryGraphState]:
    """Compile sequential 5-node LangGraph DAG using an injected async LLM callable."""

    def input_node(state: AdvisoryGraphState) -> dict[str, Any]:
        return _make_input_node(state)

    async def bull_node(state: AdvisoryGraphState) -> dict[str, Any]:
        facts = state.get("facts_prompt", "")
        bull_reply = await llm_fn(BULL_SYSTEM_PROMPT, facts)
        return {"bull_response": bull_reply}

    async def bear_node(state: AdvisoryGraphState) -> dict[str, Any]:
        facts = state.get("facts_prompt", "")
        bull_case = state.get("bull_response") or "N/A"
        user_prompt = f"{facts}\n\nBull Analyst Case:\n{bull_case}"
        bear_reply = await llm_fn(BEAR_SYSTEM_PROMPT, user_prompt)
        return {"bear_response": bear_reply}

    async def risk_node(state: AdvisoryGraphState) -> dict[str, Any]:
        facts = state.get("facts_prompt", "")
        bull_case = state.get("bull_response") or "N/A"
        bear_case = state.get("bear_response") or "N/A"
        user_prompt = (
            f"{facts}\n\nBull Analyst Case:\n{bull_case}\n\nBear Analyst Case:\n{bear_case}"
        )
        raw_reply = await llm_fn(RISK_SYSTEM_PROMPT, user_prompt)
        parsed = parse_risk_json(raw_reply)
        if parsed is None:
            return {"risk_response": raw_reply, "parsed_risk": None, "error": "parse_failed"}
        return {"risk_response": raw_reply, "parsed_risk": parsed, "error": None}

    def finalize_node(state: AdvisoryGraphState) -> dict[str, Any]:
        return _finalize_node(state)

    graph = StateGraph(AdvisoryGraphState)
    graph.add_node("input", input_node, input_schema=AdvisoryGraphState)
    graph.add_node("bull", bull_node, input_schema=AdvisoryGraphState)
    graph.add_node("bear", bear_node, input_schema=AdvisoryGraphState)
    graph.add_node("risk", risk_node, input_schema=AdvisoryGraphState)
    graph.add_node("finalize", finalize_node, input_schema=AdvisoryGraphState)

    graph.add_edge(START, "input")
    graph.add_edge("input", "bull")
    graph.add_edge("bull", "bear")
    graph.add_edge("bear", "risk")
    graph.add_edge("risk", "finalize")
    graph.add_edge("finalize", END)

    return graph.compile()


def build_risk_only_graph(
    llm_fn: LlmFn,
) -> CompiledStateGraph[AdvisoryGraphState, None, AdvisoryGraphState, AdvisoryGraphState]:
    """Compile 1-call LangGraph DAG (input -> risk -> finalize) for fast intraday review."""

    def input_node(state: AdvisoryGraphState) -> dict[str, Any]:
        return _make_input_node(state)

    async def risk_node(state: AdvisoryGraphState) -> dict[str, Any]:
        facts = state.get("facts_prompt", "")
        raw_reply = await llm_fn(RISK_SYSTEM_PROMPT, facts)
        parsed = parse_risk_json(raw_reply)
        if parsed is None:
            return {"risk_response": raw_reply, "parsed_risk": None, "error": "parse_failed"}
        return {"risk_response": raw_reply, "parsed_risk": parsed, "error": None}

    def finalize_node(state: AdvisoryGraphState) -> dict[str, Any]:
        return _finalize_node(state)

    graph = StateGraph(AdvisoryGraphState)
    graph.add_node("input", input_node, input_schema=AdvisoryGraphState)
    graph.add_node("risk", risk_node, input_schema=AdvisoryGraphState)
    graph.add_node("finalize", finalize_node, input_schema=AdvisoryGraphState)

    graph.add_edge(START, "input")
    graph.add_edge("input", "risk")
    graph.add_edge("risk", "finalize")
    graph.add_edge("finalize", END)

    return graph.compile()
