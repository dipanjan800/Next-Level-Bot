"""Deterministic pre-trade gate snapshot schema (UTC-aware datetime validator)."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.constants import ReasonCode
from shared.schemas.aliases import Mode, UtcDatetime

__all__ = ["GateSnapshot"]


class GateSnapshot(BaseModel):
    """Point-in-time deterministic pre-trade gate evaluation."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    symbol: str = Field(min_length=1, max_length=20)
    mode: Mode
    adx: float = Field(ge=0, le=100)
    choppiness: float = Field(ge=0, le=100)
    atr: float = Field(ge=0)
    rvol: float = Field(ge=0)
    bb_width: float = Field(ge=0)
    passed: bool
    reason_code: ReasonCode | None = None
    config_version: str = Field(pattern=r"^v[0-9]+$")
    ts_utc: UtcDatetime

    @model_validator(mode="after")
    def _require_reason_when_blocked(self) -> Self:
        if not self.passed and self.reason_code is None:
            raise ValueError("reason_code required when passed is False")
        return self
