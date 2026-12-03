"""Strategy output contract consumed by the execution pipeline.

Every strategy returns StrategySignal. Pipeline consumes this and nothing else.
Strategies MUST NOT place orders or call the broker.
"""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.constants import ReasonCode
from shared.schemas.aliases import SignalSide, UtcDatetime

__all__ = ["StrategySignal"]


class StrategySignal(BaseModel):
    """Pure strategy evaluation output for scalping, intraday, swing, or future modes."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    signal: SignalSide
    confidence: float = Field(ge=0.0, le=1.0)
    reason_code: ReasonCode | None = None
    strategy_mode: str = Field(min_length=1, max_length=40)
    config_version: str = Field(pattern=r"^v[0-9]+$")
    ts_utc: UtcDatetime

    @model_validator(mode="after")
    def _require_reason_when_none(self) -> Self:
        if self.signal == "NONE" and self.reason_code is None:
            raise ValueError("reason_code required when signal is NONE")
        return self
