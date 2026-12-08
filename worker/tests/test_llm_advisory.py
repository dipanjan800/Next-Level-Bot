"""Unit tests for Task 9.1b-ii Advisory assembly from LangGraph state."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from worker.advisory.graph import AdvisoryGraphState
from worker.advisory.llm_advisory import assemble_advisory_from_state
from worker.advisory.prompts import PROMPT_VERSION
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
        ts_utc=datetime(2026, 12, 8, 4, 0, tzinfo=UTC),
    )


def test_assemble_returns_none_on_error_state() -> None:
    """Graph error flag returns None so caller falls back to template."""
    state: AdvisoryGraphState = {
        "bull_response": "bull",
        "bear_response": "bear",
        "risk_response": "bad",
        "error": "parse_failed",
    }
    assert assemble_advisory_from_state(state, _intent()) is None


def test_assemble_valid_state() -> None:
    """Valid graph state builds Advisory with openrouter provider and fallback_used=False."""
    state: AdvisoryGraphState = {
        "bull_response": "Strong uptrend alignment.",
        "bear_response": "Funding slightly positive.",
        "risk_response": json.dumps(
            {
                "decision": "TRADE",
                "summary": "Setup risk/reward favorable",
                "risk_note": "Watch ADX exhaustion",
                "confidence": 0.78,
            }
        ),
        "error": None,
    }
    adv = assemble_advisory_from_state(state, _intent())
    assert adv is not None
    assert adv.provider == "openrouter"
    assert adv.prompt_version == PROMPT_VERSION
    assert adv.fallback_used is False
    assert adv.decision == "TRADE"
    assert adv.bull_view == "Strong uptrend alignment."
    assert adv.bear_view == "Funding slightly positive."
    assert adv.risk_note == "Watch ADX exhaustion"
    assert adv.summary == "Setup risk/reward favorable (LLM confidence: 0.78)"


def test_assemble_truncates_long_text() -> None:
    """Oversized bull/bear/risk/summary texts truncate safely to schema bounds."""
    long_text = "x" * 5000
    state: AdvisoryGraphState = {
        "bull_response": long_text,
        "bear_response": long_text,
        "risk_response": json.dumps(
            {
                "decision": "TRADE",
                "summary": long_text,
                "risk_note": long_text,
                "confidence": 0.5,
            }
        ),
    }
    adv = assemble_advisory_from_state(state, _intent())
    assert adv is not None
    assert len(adv.bull_view or "") == 2000
    assert len(adv.bear_view or "") == 2000
    assert len(adv.risk_note or "") == 2000
    assert len(adv.summary) == 4000
    assert adv.summary.endswith("(LLM confidence: 0.50)")


def test_assemble_handles_string_and_invalid_confidence() -> None:
    """String numeric confidence parses cleanly; non-numeric or out-of-range skips fold."""
    str_state: AdvisoryGraphState = {
        "bull_response": "bull",
        "bear_response": "bear",
        "risk_response": json.dumps(
            {
                "decision": "TRADE",
                "summary": "Valid summary",
                "risk_note": "Note",
                "confidence": "0.75",
            }
        ),
    }
    adv_str = assemble_advisory_from_state(str_state, _intent())
    assert adv_str is not None
    assert adv_str.summary == "Valid summary (LLM confidence: 0.75)"

    invalid_state: AdvisoryGraphState = {
        "bull_response": "bull",
        "bear_response": "bear",
        "risk_response": json.dumps(
            {
                "decision": "TRADE",
                "summary": "Valid summary",
                "risk_note": "Note",
                "confidence": "very_high",
            }
        ),
    }
    adv_bad = assemble_advisory_from_state(invalid_state, _intent())
    assert adv_bad is not None
    assert adv_bad.summary == "Valid summary"


def test_assemble_veto_empty_risk_note_fills_placeholder() -> None:
    """VETO decision with blank risk_note fills safe fallback text to satisfy schema."""
    state: AdvisoryGraphState = {
        "bull_response": "bull",
        "bear_response": "bear",
        "risk_response": json.dumps(
            {
                "decision": "VETO",
                "summary": "Blocked by LLM",
                "risk_note": "   ",
                "confidence": 0.2,
            }
        ),
    }
    adv = assemble_advisory_from_state(state, _intent())
    assert adv is not None
    assert adv.decision == "VETO"
    assert bool(adv.risk_note and adv.risk_note.strip())


def test_assemble_falls_back_to_generated_summary() -> None:
    """Blank summary falls back to deterministic intent summary string."""
    state: AdvisoryGraphState = {
        "bull_response": "bull",
        "bear_response": "bear",
        "risk_response": json.dumps({"decision": "TRADE", "summary": "", "risk_note": "ok"}),
    }
    adv = assemble_advisory_from_state(state, _intent())
    assert adv is not None
    assert "LONG ETHUSD intraday @ $3000, qty=2: LLM-reviewed." in adv.summary
