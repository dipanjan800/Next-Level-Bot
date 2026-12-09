"""Immutable safety caps for the trading bot; never tunable per strategy.

Enforced by StrategyConfig validator (Task 1.4b) and risk engine (Phase 8).
Any YAML value exceeding these hard limits is rejected at load time.
"""

from decimal import Decimal
from typing import Final

__all__ = [
    "KELLY_FRACTION_MAX",
    "KELLY_FRACTION_MAX_DECIMAL",
    "KELLY_WIN_PROB_DEFAULT",
    "RISK_PER_TRADE_PCT_MAX",
    "RISK_PER_TRADE_PCT_MAX_DECIMAL",
    "LEVERAGE_MAX",
    "LEVERAGE_MAX_DECIMAL",
    "MIN_SL_PCT",
    "MAX_SL_PCT",
    "PORTFOLIO_DD_MAX",
    "PORTFOLIO_DD_MAX_DECIMAL",
    "DAILY_LOSS_PCT_MAX",
    "DAILY_LOSS_PCT_MAX_DECIMAL",
    "WEEKLY_LOSS_PCT_MAX",
    "WEEKLY_LOSS_PCT_MAX_DECIMAL",
    "LLM_CALLS_PER_DAY_MAX",
    "LLM_CALLS_PER_WEEK_MAX",
    "DEFAULT_EQUITY_INR",
    "USDT_INR_RATE",
    "DEFAULT_STARTUP_SL_PCT",
    "CORRELATION_THRESHOLD",
    "CORRELATION_COMBINED_RISK_MAX_PCT",
    "FUNDING_RATE_ABS_MAX_PCT",
    "FUNDING_RATE_SANITY_MAX",
    "FUNDING_HOLD_HOURS_MIN",
    "LIQUIDATION_WARN_DISTANCE_PCT",
    "LIQUIDATION_DANGER_DISTANCE_PCT",
    "LIQUIDATION_MONITOR_INTERVAL_SECONDS",
]

KELLY_FRACTION_MAX: Final[float] = 0.5
KELLY_FRACTION_MAX_DECIMAL: Final[Decimal] = Decimal("0.5")
KELLY_WIN_PROB_DEFAULT: Final[Decimal] = Decimal("0.45")
# NOTE: "_PCT" suffix is LEGACY naming. All _PCT values are DECIMAL FRACTIONS
# (0.0005 = 0.05%), NOT percentage points. Delta /v2/tickers returns
# PERCENTAGE POINTS — always divide by 100 before passing here.
RISK_PER_TRADE_PCT_MAX: Final[float] = 0.02
# NOTE: "_PCT" suffix is LEGACY naming. All _PCT values are DECIMAL FRACTIONS
# (0.0005 = 0.05%), NOT percentage points. Delta /v2/tickers returns
# PERCENTAGE POINTS — always divide by 100 before passing here.
RISK_PER_TRADE_PCT_MAX_DECIMAL: Final[Decimal] = Decimal("0.02")
LEVERAGE_MAX: Final[float] = 5.0
LEVERAGE_MAX_DECIMAL: Final[Decimal] = Decimal("5")
MIN_SL_PCT: Final[Decimal] = Decimal("0.001")
MAX_SL_PCT: Final[Decimal] = Decimal("0.05")
PORTFOLIO_DD_MAX: Final[float] = 0.15
PORTFOLIO_DD_MAX_DECIMAL: Final[Decimal] = Decimal("0.15")
DAILY_LOSS_PCT_MAX: Final[float] = 0.02
DAILY_LOSS_PCT_MAX_DECIMAL: Final[Decimal] = Decimal("0.02")
WEEKLY_LOSS_PCT_MAX: Final[float] = 0.05
WEEKLY_LOSS_PCT_MAX_DECIMAL: Final[Decimal] = Decimal("0.05")
LLM_CALLS_PER_DAY_MAX: Final[int] = 30
LLM_CALLS_PER_WEEK_MAX: Final[int] = 180

DEFAULT_EQUITY_INR: Final[Decimal] = Decimal("10000")
USDT_INR_RATE: Final[Decimal] = Decimal("85")
DEFAULT_STARTUP_SL_PCT: Final[Decimal] = Decimal("0.02")
CORRELATION_THRESHOLD: Final[float] = 0.7
# NOTE: "_PCT" suffix is LEGACY naming. All _PCT values are DECIMAL FRACTIONS
# (0.0005 = 0.05%), NOT percentage points. Delta /v2/tickers returns
# PERCENTAGE POINTS — always divide by 100 before passing here.
CORRELATION_COMBINED_RISK_MAX_PCT: Final[Decimal] = Decimal("0.03")
# NOTE: "_PCT" suffix is LEGACY naming. All _PCT values are DECIMAL FRACTIONS
# (0.0005 = 0.05%), NOT percentage points. Delta /v2/tickers returns
# PERCENTAGE POINTS — always divide by 100 before passing here.
FUNDING_RATE_ABS_MAX_PCT: Final[Decimal] = Decimal("0.0005")
FUNDING_RATE_SANITY_MAX: Final[Decimal] = Decimal("0.01")
FUNDING_HOLD_HOURS_MIN: Final[Decimal] = Decimal("4.0")
LIQUIDATION_WARN_DISTANCE_PCT: Final[Decimal] = Decimal("0.05")
LIQUIDATION_DANGER_DISTANCE_PCT: Final[Decimal] = Decimal("0.02")
LIQUIDATION_MONITOR_INTERVAL_SECONDS: Final[int] = 10
