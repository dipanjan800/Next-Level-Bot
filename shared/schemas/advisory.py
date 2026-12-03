"""Advisory LLM output schema (advisory-only; never places orders)."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.schemas.aliases import AdvisoryDecision, LLMProvider, Mode, UtcDatetime

__all__ = ["Advisory"]


class Advisory(BaseModel):
    """Structured LangGraph or deterministic fallback trade rationale."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    symbol: str = Field(min_length=1, max_length=20)
    mode: Mode
    decision: AdvisoryDecision
    bull_view: str | None = Field(default=None, max_length=2000)
    bear_view: str | None = Field(default=None, max_length=2000)
    risk_note: str | None = Field(default=None, max_length=2000)
    summary: str = Field(min_length=1, max_length=4000)
    provider: LLMProvider
    prompt_version: str = Field(pattern=r"^p[0-9]+$")
    fallback_used: bool
    config_version: str = Field(pattern=r"^v[0-9]+$")
    ts_utc: UtcDatetime

    @model_validator(mode="after")
    def _validate_advisory_invariants(self) -> Self:
        if self.fallback_used and self.provider != "deterministic_template":
            raise ValueError("provider must be 'deterministic_template' when fallback_used is True")
        if self.decision == "VETO" and not self.risk_note:
            raise ValueError("risk_note required when decision is VETO")
        return self
