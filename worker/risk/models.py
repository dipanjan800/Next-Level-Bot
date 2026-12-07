"""Internal risk engine Pydantic models for instrument specs and eligibility."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import FUNDING_RATE_SANITY_MAX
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
    """StrategySignal enriched with lot notional, SL risk amount, and funding/eligibility state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    original_signal: StrategySignal
    product: ProductInfo
    lot_notional_inr: Decimal = Field(ge=0)
    sl_amount_inr: Decimal = Field(ge=0)
    reason_code: ReasonCode | None = None
    detail: str
    funding_rate_8h: Decimal | None = None
    funding_cost_inr: Decimal | None = None
    adjusted_tp_pct: Decimal | None = None
    funding_adjusted: bool = False
    correlation_risk_pct: Decimal | None = None
    correlation_detail: str | None = None

    @field_validator("funding_rate_8h")
    @classmethod
    def _validate_funding_rate_range(cls, v: Decimal | None) -> Decimal | None:
        if v is not None and abs(v) > FUNDING_RATE_SANITY_MAX:
            raise ValueError(
                f"funding_rate_8h={v} looks like percentage not fraction. "
                "Expected |rate| <= 0.01. If you have 0.05%, pass 0.0005 not 0.05."
            )
        return v
