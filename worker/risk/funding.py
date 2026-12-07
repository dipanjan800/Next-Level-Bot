"""Per-signal 8h perpetual funding rate guard (direction-agnostic TP adjustment)."""

from __future__ import annotations

import math
from decimal import Decimal

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import (
    FUNDING_HOLD_HOURS_MIN,
    FUNDING_RATE_ABS_MAX_PCT,
    FUNDING_RATE_SANITY_MAX,
)

__all__ = ["FUNDING_INTERVAL_HOURS", "check_funding_rate"]

FUNDING_INTERVAL_HOURS = Decimal("8")


def check_funding_rate(
    symbol: str,
    funding_rate_8h: Decimal,
    expected_hold_hours: Decimal,
    current_tp_pct: Decimal,
) -> tuple[ReasonCode | None, Decimal, str]:
    """Adjust TP upward by abs(funding_rate_8h) * periods when rate and hold exceed thresholds."""
    _ = symbol
    if not expected_hold_hours.is_finite() or expected_hold_hours <= 0:
        raise ValueError("expected_hold_hours must be finite and > 0")
    if not current_tp_pct.is_finite() or current_tp_pct <= 0:
        raise ValueError("current_tp_pct must be finite and > 0")
    if not funding_rate_8h.is_finite() or abs(funding_rate_8h) > FUNDING_RATE_SANITY_MAX:
        raise ValueError(
            f"funding_rate_8h={funding_rate_8h} exceeds sanity limit {FUNDING_RATE_SANITY_MAX}"
        )

    abs_rate = abs(funding_rate_8h)
    if abs_rate <= FUNDING_RATE_ABS_MAX_PCT:
        return (None, current_tp_pct, "funding within threshold")

    if expected_hold_hours <= FUNDING_HOLD_HOURS_MIN:
        return (None, current_tp_pct, "hold too short for funding")

    periods = math.ceil(expected_hold_hours / FUNDING_INTERVAL_HOURS)
    funding_cost_pct = abs_rate * Decimal(periods)
    adjusted_tp_pct = current_tp_pct + funding_cost_pct
    return (
        ReasonCode.FUNDING_TP_ADJUSTED,
        adjusted_tp_pct,
        f"funding_cost={funding_cost_pct} over {periods} period(s)",
    )
