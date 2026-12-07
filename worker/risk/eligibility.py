"""Per-signal instrument eligibility gate (startup disable, lot size, mode conflict)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import (
    DEFAULT_EQUITY_INR,
    RISK_PER_TRADE_PCT_MAX_DECIMAL,
    USDT_INR_RATE,
)
from shared.schemas.strategy_signal import StrategySignal
from worker.risk.models import EligibleSignal, ProductInfo
from worker.risk.startup_products import is_symbol_disabled

__all__ = ["check_instrument_eligibility"]


def check_instrument_eligibility(
    symbol: str,
    signal: StrategySignal,
    product: ProductInfo,
    entry_price_usd: Decimal,
    sl_pct: Decimal,
    equity_inr: Decimal = DEFAULT_EQUITY_INR,
    current_positions: Sequence[dict[str, Any]] | None = None,
) -> EligibleSignal:
    """Validate startup status, minimum-lot risk budget, and single-mode-per-symbol."""
    if is_symbol_disabled(symbol):
        return EligibleSignal(
            original_signal=signal,
            product=product,
            lot_notional_inr=Decimal("0"),
            sl_amount_inr=Decimal("0"),
            reason_code=ReasonCode.PAXG_DISABLED_AT_STARTUP,
            detail=f"{symbol} disabled at startup",
        )

    lot_notional_inr = (
        Decimal(product.min_trade_size) * product.contract_value * entry_price_usd * USDT_INR_RATE
    )
    sl_amount_inr = lot_notional_inr * sl_pct
    risk_budget = equity_inr * RISK_PER_TRADE_PCT_MAX_DECIMAL

    if sl_amount_inr > risk_budget:
        return EligibleSignal(
            original_signal=signal,
            product=product,
            lot_notional_inr=lot_notional_inr,
            sl_amount_inr=sl_amount_inr,
            reason_code=ReasonCode.LOT_TOO_LARGE,
            detail=f"sl_amount={sl_amount_inr} > budget={risk_budget}",
        )

    if current_positions:
        for pos in current_positions:
            if pos.get("symbol") == symbol and pos.get("mode") != signal.strategy_mode:
                return EligibleSignal(
                    original_signal=signal,
                    product=product,
                    lot_notional_inr=lot_notional_inr,
                    sl_amount_inr=sl_amount_inr,
                    reason_code=ReasonCode.MODE_CONFLICT_BLOCKED,
                    detail=f"{symbol} open position conflicts with mode={pos.get('mode')}",
                )

    return EligibleSignal(
        original_signal=signal,
        product=product,
        lot_notional_inr=lot_notional_inr,
        sl_amount_inr=sl_amount_inr,
        reason_code=None,
        detail="eligible",
    )
