"""Startup /v2/products contract loader and PAXG lot-budget validator."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import (
    DEFAULT_EQUITY_INR,
    DEFAULT_STARTUP_SL_PCT,
    RISK_PER_TRADE_PCT_MAX_DECIMAL,
    USDT_INR_RATE,
)
from shared.logging_config import get_logger
from worker.data.rest_client import DeltaRestClient
from worker.risk.models import ProductInfo

__all__ = [
    "DEFAULT_PAXG_PRICE_USD",
    "DISABLED_SYMBOLS",
    "PRODUCT_REGISTRY",
    "TRACKED_SYMBOLS",
    "get_paxg_price_estimate_usd",
    "init_startup_products",
    "is_symbol_disabled",
]

TRACKED_SYMBOLS: tuple[str, ...] = ("BTCUSD", "ETHUSD", "PAXGUSD")
DEFAULT_PAXG_PRICE_USD: Decimal = Decimal("2500")

PRODUCT_REGISTRY: dict[str, ProductInfo] = {}
DISABLED_SYMBOLS: set[str] = set()

logger = get_logger(__name__)


def get_paxg_price_estimate_usd() -> Decimal:
    """Return conservative gold spot estimate in USD for startup PAXG notional check."""
    return DEFAULT_PAXG_PRICE_USD


def is_symbol_disabled(symbol: str) -> bool:
    """Return True if symbol was disabled during startup validation."""
    return symbol in DISABLED_SYMBOLS


def _parse_product(raw: dict[str, Any]) -> ProductInfo:
    """Parse raw /v2/products item into strict Decimal ProductInfo."""
    return ProductInfo(
        symbol=str(raw["symbol"]),
        contract_value=Decimal(str(raw["contract_value"])),
        min_trade_size=int(raw["min_trade_size"]),
        tick_size=Decimal(str(raw["tick_size"])),
        max_leverage=Decimal(str(raw["max_leverage"])),
    )


async def init_startup_products(
    rest_client: DeltaRestClient,
    *,
    equity_inr: Decimal = DEFAULT_EQUITY_INR,
) -> None:
    """Fetch Delta /v2/products (fail-closed) and validate PAXG minimum lot risk budget."""
    PRODUCT_REGISTRY.clear()
    DISABLED_SYMBOLS.clear()

    try:
        raw_products = await rest_client.fetch_products()
    except Exception as exc:
        logger.error(
            "startup_products_fetch_failed",
            error_type=type(exc).__name__,
            exc_info=True,
        )
        raise

    tracked_set = set(TRACKED_SYMBOLS)
    for raw in raw_products:
        sym = raw.get("symbol")
        if isinstance(sym, str) and sym in tracked_set:
            PRODUCT_REGISTRY[sym] = _parse_product(raw)

    for sym in TRACKED_SYMBOLS:
        if sym != "PAXGUSD" and sym not in PRODUCT_REGISTRY:
            logger.warning("tracked_symbol_missing_in_products", symbol=sym)

    paxg = PRODUCT_REGISTRY.get("PAXGUSD")
    if paxg is None:
        DISABLED_SYMBOLS.add("PAXGUSD")
        logger.warning(
            "PAXG_DISABLED_AT_STARTUP",
            reason_code=ReasonCode.PAXG_DISABLED_AT_STARTUP.value,
            detail="PAXGUSD missing from /v2/products",
        )
    else:
        lot_notional_inr = (
            Decimal(paxg.min_trade_size)
            * paxg.contract_value
            * get_paxg_price_estimate_usd()
            * USDT_INR_RATE
        )
        sl_amount = lot_notional_inr * DEFAULT_STARTUP_SL_PCT
        risk_budget = equity_inr * RISK_PER_TRADE_PCT_MAX_DECIMAL
        if sl_amount > risk_budget:
            DISABLED_SYMBOLS.add("PAXGUSD")
            logger.warning(
                "PAXG_DISABLED_AT_STARTUP",
                reason_code=ReasonCode.PAXG_DISABLED_AT_STARTUP.value,
                sl_amount_inr=str(sl_amount),
                risk_budget_inr=str(risk_budget),
            )

    logger.info(
        "startup_products_loaded",
        products_count=len(PRODUCT_REGISTRY),
        disabled=sorted(DISABLED_SYMBOLS),
    )
