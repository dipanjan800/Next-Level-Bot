"""Worker risk engine package."""

from worker.risk.correlation import (
    check_correlation_cap,
    compute_correlations,
    get_correlation,
)
from worker.risk.eligibility import check_instrument_eligibility
from worker.risk.funding import check_funding_rate
from worker.risk.kill_switch import (
    ALLOWED_TRANSITIONS,
    AUTO_RESUMABLE_REASONS,
    AUTO_RESUME_CLEARED_BY,
    AUTO_RESUME_COOLDOWN,
    InvalidTransitionError,
    KillSwitchState,
    auto_resume_check,
    can_auto_resume,
    log_reconciliation_failed,
    read_current_state,
    transition_to_halted_auto,
    transition_to_halted_manual,
    transition_to_normal,
    transition_to_recovering,
)
from worker.risk.models import (
    EligibleSignal,
    HaltStateSnapshot,
    PortfolioLimitVerdict,
    PortfolioRiskState,
    PositionIntent,
    ProductInfo,
)
from worker.risk.portfolio_risk import (
    check_portfolio_limits,
    compute_portfolio_risk_state,
    fail_closed_verdict,
    get_ist_day_start_utc,
    get_ist_week_start_utc,
)
from worker.risk.position_sizer import compute_position_size
from worker.risk.startup_products import (
    DISABLED_SYMBOLS,
    PRODUCT_REGISTRY,
    init_startup_products,
)

__all__ = [
    "DISABLED_SYMBOLS",
    "PRODUCT_REGISTRY",
    "ALLOWED_TRANSITIONS",
    "AUTO_RESUMABLE_REASONS",
    "AUTO_RESUME_CLEARED_BY",
    "AUTO_RESUME_COOLDOWN",
    "EligibleSignal",
    "HaltStateSnapshot",
    "InvalidTransitionError",
    "KillSwitchState",
    "PortfolioLimitVerdict",
    "PortfolioRiskState",
    "PositionIntent",
    "ProductInfo",
    "auto_resume_check",
    "can_auto_resume",
    "check_correlation_cap",
    "check_funding_rate",
    "check_instrument_eligibility",
    "check_portfolio_limits",
    "compute_correlations",
    "compute_portfolio_risk_state",
    "compute_position_size",
    "fail_closed_verdict",
    "get_correlation",
    "get_ist_day_start_utc",
    "get_ist_week_start_utc",
    "init_startup_products",
    "log_reconciliation_failed",
    "read_current_state",
    "transition_to_halted_auto",
    "transition_to_halted_manual",
    "transition_to_normal",
    "transition_to_recovering",
]
