"""Worker risk engine package."""

from worker.risk.correlation import (
    check_correlation_cap,
    compute_correlations,
    get_correlation,
)
from worker.risk.eligibility import check_instrument_eligibility
from worker.risk.funding import check_funding_rate
from worker.risk.models import EligibleSignal, ProductInfo
from worker.risk.startup_products import (
    DISABLED_SYMBOLS,
    PRODUCT_REGISTRY,
    init_startup_products,
)

__all__ = [
    "DISABLED_SYMBOLS",
    "PRODUCT_REGISTRY",
    "EligibleSignal",
    "ProductInfo",
    "check_correlation_cap",
    "check_funding_rate",
    "check_instrument_eligibility",
    "compute_correlations",
    "get_correlation",
    "init_startup_products",
]
