"""Pydantic models and exceptions for Delta Exchange India bracket order execution."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from shared.schemas.aliases import UtcDatetime

__all__ = ["BracketExecutionError", "OrderResult"]


class OrderResult(BaseModel):
    """Normalized result returned after submitting an atomic Delta bracket order."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    client_order_id: str = Field(min_length=1, max_length=32)
    broker_order_id: int | None = None
    symbol: str = Field(min_length=1, max_length=20)
    side: Literal["LONG", "SHORT"]
    qty: int = Field(gt=0)
    status: Literal["submitted", "failed"]
    raw_state: str | None = None
    submitted_at: UtcDatetime | datetime
    error_detail: str | None = None


class BracketExecutionError(Exception):
    """Raised fail-closed when leverage sync or bracket order placement fails."""

    def __init__(
        self,
        reason: str,
        *,
        http_status: int | None = None,
        delta_error: str | None = None,
    ) -> None:
        self.reason = reason
        self.http_status = http_status
        self.delta_error = delta_error
        super().__init__(reason)
