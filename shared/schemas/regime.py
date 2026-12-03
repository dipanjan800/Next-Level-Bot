"""Market regime snapshot schema (UTC-aware datetime validator)."""

from pydantic import BaseModel, ConfigDict, Field

from shared.schemas.aliases import Mode, RegimeType, UtcDatetime

__all__ = ["Regime"]


class Regime(BaseModel):
    """Point-in-time market regime classification with hysteresis state."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    symbol: str = Field(min_length=1, max_length=20)
    mode: Mode
    regime: RegimeType
    adx_value: float = Field(ge=0, le=100)
    hysteresis_state: str = Field(min_length=1, max_length=40)
    upper_tf_regime: RegimeType | None = None
    mtf_aligned: bool
    ts_utc: UtcDatetime
