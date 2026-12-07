"""Internal risk engine Pydantic models for instrument specs and eligibility."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from shared.constants.reason_codes import ReasonCode
from shared.schemas.strategy_signal import StrategySignal

__all__ = ["EligibleSignal", "ProductInfo"]


class ProductInfo(BaseModel):
    """Delta Exchange India futures contract specification from /v2/products."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    symbol: str = Field(min_length=1, max_length=20)
    contract_value: Decimal = Field(gt=0)
    min_trade_size: int = Field(gt=0)
    tick_size: Decimal = Field(gt=0)
    max_leverage: Decimal = Field(gt=0)


class EligibleSignal(BaseModel):
    """StrategySignal enriched with lot notional, SL risk amount, and eligibility verdict."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    original_signal: StrategySignal
    product: ProductInfo
    lot_notional_inr: Decimal = Field(ge=0)
    sl_amount_inr: Decimal = Field(ge=0)
    reason_code: ReasonCode | None = None
    detail: str
