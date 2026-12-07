"""Deterministic rule-based advisory generator (fallback & baseline; no LLM calls)."""

from __future__ import annotations

from datetime import UTC
from decimal import Decimal

from shared.constants.risk_limits import DEFAULT_EQUITY_INR
from shared.schemas.advisory import Advisory
from shared.schemas.structure import StructureState
from worker.risk.models import EligibleSignal, PortfolioRiskState, PositionIntent
from worker.strategy.regime import RegimeClassification

__all__ = ["BEAR_VIEW_TEMPLATE_DISCLAIMER", "build_template_advisory"]

BEAR_VIEW_TEMPLATE_DISCLAIMER = (
    "Not analyzed (deterministic mode). Enable LLM advisory for counterargument review."
)

_HIGH_CONF_THRESHOLD = 0.8
_MEDIUM_CONF_THRESHOLD = 0.6
_PCT_MULTIPLIER = Decimal("100")
_MAX_SECTION_LEN = 2000
_MAX_SUMMARY_LEN = 4000


def _format_regime(regime: RegimeClassification | None) -> tuple[str, str]:
    """Return compact regime label and detailed regime clause for bull_view."""
    if regime is None:
        return ("UNKNOWN", "regime unavailable")

    label = regime.regime if regime.direction == "FLAT" else f"{regime.regime}_{regime.direction}"
    slope_pct = regime.ema200_slope * 100.0
    detail = f"{label} (ADX {regime.adx_value:.1f}, EMA200 slope {slope_pct:+.2f}%)"
    return (label, detail)


def _format_structure(structure: StructureState | None) -> tuple[str, str, str]:
    """Return (confidence_str, sweep_str, ob_str) from optional StructureState."""
    if structure is None:
        return ("unknown", "no structure", "no structure")

    score = float(structure.confluence_score)
    if score > _HIGH_CONF_THRESHOLD:
        tier = "high"
    elif score >= _MEDIUM_CONF_THRESHOLD:
        tier = "medium"
    else:
        tier = "low"
    conf_str = f"{score:.2f} ({tier})"

    if structure.signal == "NONE":
        return (conf_str, "no structure", "no structure")

    sweep_str = (
        f"{structure.sweep_type} sweep at ${structure.sweep_level}"
        if structure.sweep_type is not None
        else "no sweep"
    )
    ob_str = (
        f"unmitigated OB ${structure.ob_zone_low}-${structure.ob_zone_high}"
        if structure.ob_zone_low is not None and structure.ob_zone_high is not None
        else "no OB"
    )
    return (conf_str, sweep_str, ob_str)


def build_template_advisory(
    intent: PositionIntent,
    regime: RegimeClassification | None,
    structure: StructureState | None,
    eligible: EligibleSignal | None,
    risk_state: PortfolioRiskState | None,
) -> Advisory:
    """Build deterministic dashboard-ready Advisory from cycle state without calling an LLM."""
    regime_label, regime_full = _format_regime(regime)
    conf_str, sweep_str, ob_str = _format_structure(structure)

    equity = (
        risk_state.current_equity_inr
        if risk_state is not None and risk_state.current_equity_inr > 0
        else DEFAULT_EQUITY_INR
    )
    risk_pct = (intent.risk_amount_inr / equity) * _PCT_MULTIPLIER

    funding_note = ""
    if (
        eligible is not None
        and eligible.funding_rate_8h is not None
        and eligible.funding_rate_8h != 0
    ):
        funding_pct = eligible.funding_rate_8h * _PCT_MULTIPLIER
        funding_note = f" Funding-adjusted (8h rate {funding_pct:+.4f}%)."

    bull_view = (
        f"Regime: {regime_full}. Structure: {sweep_str}, {ob_str}. Confluence: {conf_str}."
    )[:_MAX_SECTION_LEN]

    sl_pct_val = intent.sl_distance_pct * _PCT_MULTIPLIER
    tp_pct_val = intent.tp_distance_pct * _PCT_MULTIPLIER
    risk_parts = [
        f"Risk ₹{intent.risk_amount_inr:.2f} ({risk_pct:.2f}% of ₹{equity:.2f} equity).",
        f"{intent.side} {intent.qty} contract(s) @ ${intent.entry_price_usd}.",
        f"SL ${intent.sl_price_usd} (-{sl_pct_val:.2f}%).",
        f"TP ${intent.tp_price_usd} (+{tp_pct_val:.2f}%, funding-adjusted).{funding_note}",
    ]
    if risk_state is not None:
        dd_pct = risk_state.cumulative_dd_pct * _PCT_MULTIPLIER
        risk_parts.append(f"Portfolio DD {dd_pct:+.2f}% (limit 15%).")
    risk_parts.append("Watch: If ADX drops below 20 → no-trade zone.")
    risk_note = " ".join(part.strip() for part in risk_parts)[:_MAX_SECTION_LEN]

    summary = (
        f"{intent.side} {intent.symbol} {intent.mode} @ "
        f"${intent.entry_price_usd}, qty={intent.qty}: "
        f"{regime_label} + {sweep_str} + OB. "
        f"Risk {risk_pct:.2f}% | Confidence {conf_str}."
    )[:_MAX_SUMMARY_LEN]

    ts_utc = intent.ts_utc.astimezone(UTC) if intent.ts_utc.tzinfo is not None else intent.ts_utc

    return Advisory(
        symbol=intent.symbol,
        mode=intent.mode,
        decision="TRADE",
        bull_view=bull_view,
        bear_view=BEAR_VIEW_TEMPLATE_DISCLAIMER,
        risk_note=risk_note,
        summary=summary,
        provider="deterministic_template",
        prompt_version="p0",
        fallback_used=True,
        config_version=intent.config_version,
        ts_utc=ts_utc,
    )
