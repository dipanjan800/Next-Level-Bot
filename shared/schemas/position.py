"""Open position schema with Decimal precision for prices and INR PnL.

Prices (entry_price, sl_price, tp_price) are quoted in USDT (Delta broker quote).
unrealized_pnl_inr is denominated in INR and may be negative.
"""

from decimal import Decimal
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shared.schemas.aliases import Mode, SignalSide, UtcDatetime

__all__ = ["Position"]


class Position(BaseModel):
    """Active futures position snapshot with strict SL/TP bracket geometry."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    symbol: str = Field(min_length=1, max_length=20)
    mode: Mode
    side: SignalSide
    qty: Decimal = Field(gt=0, max_digits=20, decimal_places=8)
    entry_price: Decimal = Field(gt=0, max_digits=20, decimal_places=6)
    sl_price: Decimal = Field(gt=0, max_digits=20, decimal_places=6)
    tp_price: Decimal = Field(gt=0, max_digits=20, decimal_places=6)
    liquidation_dist_pct: float = Field(ge=0, le=100)
    unrealized_pnl_inr: Decimal = Field(max_digits=15, decimal_places=2)
    config_version: str = Field(pattern=r"^v[0-9]+$")
    ts_utc: UtcDatetime

    @model_validator(mode="after")
    def _validate_side_and_bracket_geometry(self) -> Self:
        if self.side not in ("LONG", "SHORT"):
            raise ValueError("position side must be LONG or SHORT")
        if self.side == "LONG" and not (self.sl_price < self.entry_price < self.tp_price):
            raise ValueError("LONG position requires sl_price < entry_price < tp_price")
        if self.side == "SHORT" and not (self.tp_price < self.entry_price < self.sl_price):
            raise ValueError("SHORT position requires tp_price < entry_price < sl_price")
        return self
