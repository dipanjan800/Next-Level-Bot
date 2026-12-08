"""Internal risk engine Pydantic models for instrument specs and eligibility."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import (
    FUNDING_RATE_SANITY_MAX,
    KELLY_FRACTION_MAX_DECIMAL,
    LEVERAGE_MAX_DECIMAL,
)
from shared.schemas.aliases import HaltStateName, Mode, UtcDatetime
from shared.schemas.strategy_signal import StrategySignal

__all__ = [
    "EligibleSignal",
    "HaltStateSnapshot",
    "PortfolioLimitVerdict",
    "PortfolioRiskState",
    "PositionIntent",
    "ProductInfo",
]


class ProductInfo(BaseModel):
    """Delta Exchange India futures contract specification from /v2/products."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    product_id: int = Field(gt=0)
    symbol: str = Field(min_length=1, max_length=20)
    contract_value: Decimal = Field(gt=0)
    min_trade_size: int = Field(gt=0)
    tick_size: Decimal = Field(gt=0)
    max_leverage: Decimal = Field(gt=0)
    leverage_slider_values: tuple[int, ...] = Field(default=(1, 2, 5, 10), min_length=1)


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


class PositionIntent(BaseModel):
    """Sized futures trade intent with tick-rounded SL/TP and verified INR risk."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    symbol: str = Field(min_length=1, max_length=20)
    mode: Mode
    side: Literal["LONG", "SHORT"]
    qty: int = Field(gt=0)
    entry_price_usd: Decimal = Field(gt=0)
    sl_price_usd: Decimal = Field(gt=0)
    tp_price_usd: Decimal = Field(gt=0)
    sl_distance_pct: Decimal = Field(gt=0)
    tp_distance_pct: Decimal = Field(gt=0)
    position_notional_inr: Decimal = Field(gt=0)
    risk_amount_inr: Decimal = Field(gt=0)
    leverage: Decimal = Field(gt=0, le=LEVERAGE_MAX_DECIMAL)
    kelly_fraction_used: Decimal = Field(gt=0, le=KELLY_FRACTION_MAX_DECIMAL)
    config_version: str = Field(pattern=r"^v[0-9]+$")
    ts_utc: UtcDatetime | datetime

    @model_validator(mode="after")
    def _validate_bracket_geometry(self) -> Self:
        if self.side == "LONG" and not (
            self.sl_price_usd < self.entry_price_usd < self.tp_price_usd
        ):
            raise ValueError("LONG requires sl_price_usd < entry_price_usd < tp_price_usd")
        if self.side == "SHORT" and not (
            self.tp_price_usd < self.entry_price_usd < self.sl_price_usd
        ):
            raise ValueError("SHORT requires tp_price_usd < entry_price_usd < sl_price_usd")
        return self


class PortfolioRiskState(BaseModel):
    """Snapshot of portfolio equity, peak drawdown, and IST daily/weekly PnL ratios."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    starting_equity_inr: Decimal = Field(gt=0)
    current_equity_inr: Decimal
    peak_equity_inr: Decimal = Field(gt=0)
    cumulative_pnl_inr: Decimal
    daily_pnl_inr: Decimal
    weekly_pnl_inr: Decimal
    cumulative_dd_pct: Decimal = Field(le=0)
    daily_dd_pct: Decimal
    weekly_dd_pct: Decimal
    computed_at: UtcDatetime | datetime


class PortfolioLimitVerdict(BaseModel):
    """Portfolio drawdown check result; DD breaches block entries with should_halt=False."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed: bool
    should_halt: bool = False
    reason_code: ReasonCode | None = None
    detail: str
    state: PortfolioRiskState | None = None

    @model_validator(mode="after")
    def _validate_verdict_consistency(self) -> Self:
        if self.allowed and self.reason_code is not None:
            raise ValueError("allowed=True requires reason_code=None")
        if not self.allowed and self.reason_code is None:
            raise ValueError("allowed=False requires a non-None reason_code")
        return self


class HaltStateSnapshot(BaseModel):
    """Database snapshot of singleton system_state (allows synthetic fail-closed fallback)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    state: HaltStateName
    trading_halted: bool
    halt_reason: ReasonCode | None = None
    halt_triggered_at: UtcDatetime | datetime | None = None
    halt_cleared_at: UtcDatetime | datetime | None = None
    halt_cleared_by: str | None = Field(default=None, min_length=1, max_length=100)
    ts_utc: UtcDatetime | datetime
