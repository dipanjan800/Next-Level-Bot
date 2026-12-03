"""Persistent kill-switch state machine schema (system_state contract)."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.constants import ReasonCode
from shared.schemas.aliases import HaltStateName, UtcDatetime

__all__ = ["HaltState"]


class HaltState(BaseModel):
    """Singleton system_state contract enforcing kill-switch invariants."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    state: HaltStateName
    trading_halted: bool
    halt_reason: ReasonCode | None = None
    halt_triggered_at: UtcDatetime | None = None
    halt_cleared_at: UtcDatetime | None = None
    halt_cleared_by: str | None = Field(default=None, max_length=100)
    ts_utc: UtcDatetime

    @model_validator(mode="after")
    def _validate_halt_invariants(self) -> Self:
        if self.state == "NORMAL":
            if self.trading_halted:
                raise ValueError("trading_halted must be False when state is NORMAL")
            if self.halt_reason is not None:
                raise ValueError("halt_reason must be None when state is NORMAL")
        elif self.state in ("HALTED_AUTO", "HALTED_MANUAL"):
            if not self.trading_halted:
                raise ValueError("trading_halted must be True when state is halted")
            if self.halt_reason is None:
                raise ValueError("halt_reason required when state is halted")
            if self.halt_triggered_at is None:
                raise ValueError("halt_triggered_at required when state is halted")
        elif self.state == "RECOVERING":
            if not self.trading_halted:
                raise ValueError("trading_halted must remain True during RECOVERING")
            if self.halt_reason is None:
                raise ValueError("halt_reason required during RECOVERING")

        if self.halt_cleared_at is not None and not self.halt_cleared_by:
            raise ValueError("halt_cleared_by required when halt_cleared_at is set")
        return self
