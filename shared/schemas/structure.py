"""Liquidity sweep and order-block structure snapshot schema."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.constants import ReasonCode
from shared.schemas.aliases import Mode, SignalSide, UtcDatetime

__all__ = ["StructureState"]


class StructureState(BaseModel):
    """Point-in-time pyvsmc sweep and order-block confluence snapshot."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    symbol: str = Field(min_length=1, max_length=20)
    mode: Mode
    signal: SignalSide
    sweep_type: Literal["bullish", "bearish"] | None = None
    sweep_level: float | None = Field(default=None, ge=0)
    ob_zone_high: float | None = Field(default=None, ge=0)
    ob_zone_low: float | None = Field(default=None, ge=0)
    confluence_score: float = Field(ge=0, le=1)
    reason_code: ReasonCode | None = None
    ts_utc: UtcDatetime

    @model_validator(mode="after")
    def _validate_signal_requirements(self) -> Self:
        if self.signal == "NONE" and self.reason_code is None:
            raise ValueError("reason_code required when signal is NONE")
        if self.signal in ("LONG", "SHORT"):
            if self.ob_zone_high is None or self.ob_zone_low is None:
                raise ValueError("ob_zone_high and ob_zone_low required for LONG/SHORT signal")
            if self.ob_zone_low >= self.ob_zone_high:
                raise ValueError("ob_zone_low must be strictly less than ob_zone_high")
        return self
