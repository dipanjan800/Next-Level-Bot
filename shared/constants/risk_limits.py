"""Immutable safety caps for the trading bot; never tunable per strategy.

Enforced by StrategyConfig validator (Task 1.4b) and risk engine (Phase 8).
Any YAML value exceeding these hard limits is rejected at load time.
"""

from typing import Final

__all__ = [
    "KELLY_FRACTION_MAX",
    "RISK_PER_TRADE_PCT_MAX",
    "LEVERAGE_MAX",
    "PORTFOLIO_DD_MAX",
    "DAILY_LOSS_PCT_MAX",
    "WEEKLY_LOSS_PCT_MAX",
    "LLM_CALLS_PER_DAY_MAX",
    "LLM_CALLS_PER_WEEK_MAX",
]

KELLY_FRACTION_MAX: Final[float] = 0.5
RISK_PER_TRADE_PCT_MAX: Final[float] = 0.02
LEVERAGE_MAX: Final[float] = 5.0
PORTFOLIO_DD_MAX: Final[float] = 0.15
DAILY_LOSS_PCT_MAX: Final[float] = 0.02
WEEKLY_LOSS_PCT_MAX: Final[float] = 0.05
LLM_CALLS_PER_DAY_MAX: Final[int] = 30
LLM_CALLS_PER_WEEK_MAX: Final[int] = 180
