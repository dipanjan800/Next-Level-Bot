"""LangGraph + OpenRouter advisory runner and Pydantic Advisory assembler."""

from __future__ import annotations

import math
from datetime import UTC
from typing import cast

from shared.logging_config import get_logger
from shared.schemas.advisory import Advisory
from shared.schemas.aliases import AdvisoryDecision
from shared.schemas.structure import StructureState
from worker.advisory.graph import AdvisoryGraphState, build_graph, parse_risk_json
from worker.advisory.openrouter import OpenRouterClient
from worker.advisory.prompts import PROMPT_VERSION, build_facts_prompt
from worker.risk.models import EligibleSignal, PortfolioRiskState, PositionIntent
from worker.strategy.regime import RegimeClassification

__all__ = ["assemble_advisory_from_state", "generate_llm_advisory"]

_MAX_SECTION_LEN = 2000
_MAX_SUMMARY_LEN = 4000

logger = get_logger(__name__)


def _normalize_decision(raw: object) -> AdvisoryDecision:
    """Narrow parsed decision string into canonical AdvisoryDecision literal."""
    text = str(raw).strip().upper() if raw is not None else "TRADE"
    if text == "NO_TRADE":
        return "NO_TRADE"
    if text == "VETO":
        return "VETO"
    return "TRADE"


def assemble_advisory_from_state(
    state: AdvisoryGraphState,
    intent: PositionIntent,
) -> Advisory | None:
    """Build Advisory(provider='openrouter', fallback_used=False) or None on graph error."""
    if state.get("error"):
        return None

    bull = (state.get("bull_response") or "").strip()
    bear = (state.get("bear_response") or "").strip()
    risk_response = (state.get("risk_response") or "").strip()

    parsed_existing = state.get("parsed_risk")
    risk_data = (
        parsed_existing
        if isinstance(parsed_existing, dict)
        else (parse_risk_json(risk_response) or {})
    )

    decision = _normalize_decision(risk_data.get("decision", "TRADE"))

    risk_note_raw = risk_data.get("risk_note", "")
    if not isinstance(risk_note_raw, str) or not risk_note_raw.strip():
        risk_note_raw = risk_response or "No risk note provided."
    risk_note = risk_note_raw.strip()[:_MAX_SECTION_LEN]
    if decision == "VETO" and not risk_note:
        risk_note = "No risk note provided."

    summary_raw = risk_data.get("summary", "")
    if not isinstance(summary_raw, str) or not summary_raw.strip():
        summary_raw = (
            f"{intent.side} {intent.symbol} {intent.mode} "
            f"@ ${intent.entry_price_usd}, qty={intent.qty}: "
            f"LLM-reviewed. Risk {intent.risk_amount_inr}."
        )
    summary_clean = summary_raw.strip()

    confidence_raw = risk_data.get("confidence")
    confidence_suffix = ""
    if confidence_raw is not None and not isinstance(confidence_raw, bool):
        try:
            conf_val = float(confidence_raw)
        except (ValueError, TypeError):
            conf_val = float("nan")
        if math.isfinite(conf_val) and 0.0 <= conf_val <= 1.0:
            confidence_suffix = f" (LLM confidence: {conf_val:.2f})"

    if confidence_suffix:
        allowed = _MAX_SUMMARY_LEN - len(confidence_suffix)
        summary = summary_clean[:allowed] + confidence_suffix
    else:
        summary = summary_clean[:_MAX_SUMMARY_LEN]

    ts_utc = intent.ts_utc.astimezone(UTC) if intent.ts_utc.tzinfo is not None else intent.ts_utc

    return Advisory(
        symbol=intent.symbol,
        mode=intent.mode,
        decision=decision,
        bull_view=bull[:_MAX_SECTION_LEN] or "No bull case produced.",
        bear_view=bear[:_MAX_SECTION_LEN] or "No bear case produced.",
        risk_note=risk_note,
        summary=summary,
        provider="openrouter",
        prompt_version=PROMPT_VERSION,
        fallback_used=False,
        config_version=intent.config_version,
        ts_utc=ts_utc,
    )


async def generate_llm_advisory(
    intent: PositionIntent,
    regime: RegimeClassification | None,
    structure: StructureState | None,
    eligible: EligibleSignal | None,
    risk_state: PortfolioRiskState | None,
    llm_client: OpenRouterClient,
) -> Advisory | None:
    """Execute sequential LangGraph DAG via OpenRouterClient; return None on any error."""
    try:
        graph = build_graph(llm_fn=llm_client.complete)
        initial_state: AdvisoryGraphState = {
            "intent": intent,
            "regime": regime,
            "structure": structure,
            "eligible": eligible,
            "risk_state": risk_state,
            "facts_prompt": build_facts_prompt(intent, regime, structure, eligible, risk_state),
        }
        final_state = await graph.ainvoke(initial_state)
        return assemble_advisory_from_state(cast(AdvisoryGraphState, final_state), intent)
    except Exception as exc:
        logger.warning(
            "llm_advisory_failed",
            mode=intent.mode,
            symbol=intent.symbol,
            error_type=type(exc).__name__,
            exc_info=True,
        )
        return None
