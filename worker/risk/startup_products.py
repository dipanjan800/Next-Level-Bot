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
    "LIVE_PRODUCT_FALLBACKS",
    "PRODUCT_REGISTRY",
    "TRACKED_SYMBOLS",
    "get_paxg_price_estimate_usd",
    "init_startup_products",
    "is_symbol_disabled",
]

TRACKED_SYMBOLS: tuple[str, ...] = ("BTCUSD", "ETHUSD", "PAXGUSD")
DEFAULT_PAXG_PRICE_USD: Decimal = Decimal("2500")

# Verified against https://api.india.delta.exchange/v2/products (2026-12-08)
# because both live and demo /v2/products return null for min_trade_size & max_leverage.
LIVE_PRODUCT_FALLBACKS: dict[str, dict[str, Any]] = {
    "BTCUSD": {
        "product_id": 27,
        "min_trade_size": 1,
        "max_leverage": "200",
        "leverage_slider_values": (1, 10, 25, 50, 100, 150, 200),
    },
    "ETHUSD": {
        "product_id": 3136,
        "min_trade_size": 1,
        "max_leverage": "200",
        "leverage_slider_values": (1, 2, 5, 10, 25, 50, 100, 200),
    },
    "PAXGUSD": {
        "product_id": 123006,
        "min_trade_size": 1,
        "max_leverage": "100",
        "leverage_slider_values": (1, 5, 10, 25, 50, 100),
    },
}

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
    """Parse raw /v2/products item into strict Decimal ProductInfo with live fallbacks."""
    symbol = str(raw["symbol"])
    fallback = LIVE_PRODUCT_FALLBACKS.get(symbol, {})
    fallback_fields: list[str] = []

    raw_id = raw.get("id")
    if raw_id is not None:
        product_id = int(raw_id)
    elif "product_id" in fallback:
        product_id = int(fallback["product_id"])
        fallback_fields.append("product_id")
    else:
        raise ValueError(f"Missing product id for {symbol}")

    raw_min_size = raw.get("min_trade_size")
    if raw_min_size is not None:
        min_trade_size = int(raw_min_size)
    elif "min_trade_size" in fallback:
        min_trade_size = int(fallback["min_trade_size"])
        fallback_fields.append("min_trade_size")
    else:
        min_trade_size = 1
        fallback_fields.append("min_trade_size")

    raw_max_lev = raw.get("max_leverage")
    if raw_max_lev is not None:
        max_leverage = Decimal(str(raw_max_lev))
    elif "max_leverage" in fallback:
        max_leverage = Decimal(str(fallback["max_leverage"]))
        fallback_fields.append("max_leverage")
    else:
        raise ValueError(f"Missing max_leverage for {symbol}")

    ui_cfg = raw.get("ui_config")
    raw_slider = ui_cfg.get("leverage_slider_values") if isinstance(ui_cfg, dict) else None
    parsed_slider = (
        tuple(sorted({int(v) for v in raw_slider if int(v) > 0}))
        if isinstance(raw_slider, list)
        else ()
    )
    if parsed_slider:
        slider_values = parsed_slider
    elif "leverage_slider_values" in fallback:
        slider_values = tuple(int(v) for v in fallback["leverage_slider_values"])
        fallback_fields.append("leverage_slider_values")
    else:
        slider_values = (1,)
        fallback_fields.append("leverage_slider_values")

    if fallback_fields:
        logger.warning(
            "using_fallback_product_meta",
            symbol=symbol,
            fallback_fields=fallback_fields,
        )

    return ProductInfo(
        product_id=product_id,
        symbol=symbol,
        contract_value=Decimal(str(raw["contract_value"])),
        min_trade_size=min_trade_size,
        tick_size=Decimal(str(raw["tick_size"])),
        max_leverage=max_leverage,
        leverage_slider_values=slider_values,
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
