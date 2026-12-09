"""Deterministic client_order_id generation and DB idempotency checks."""

from __future__ import annotations

import hashlib

from worker.db import fetch_one

__all__ = [
    "CLIENT_ORDER_ID_MAX_LEN",
    "compute_client_order_id",
    "compute_emergency_close_id",
    "is_client_order_id_used",
]

CLIENT_ORDER_ID_MAX_LEN = 32
_SQL_CLIENT_ORDER_ID_EXISTS = "SELECT 1 AS used FROM trades WHERE client_order_id = $1"


def compute_client_order_id(symbol: str, cycle_ts_iso: str, side: str) -> str:
    """Compute Delta-compatible 32-char SHA-256 prefix from symbol, cycle timestamp, and side."""
    raw = f"{symbol}:{cycle_ts_iso}:{side}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:CLIENT_ORDER_ID_MAX_LEN]


def compute_emergency_close_id(symbol: str, timestamp_iso: str) -> str:
    """Compute unique 32-char SHA-256 client_order_id for an emergency close attempt."""
    raw = f"{symbol}:{timestamp_iso}:emergency_close"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:CLIENT_ORDER_ID_MAX_LEN]


async def is_client_order_id_used(client_order_id: str) -> bool:
    """Return True if client_order_id already exists in Postgres trades."""
    row = await fetch_one(_SQL_CLIENT_ORDER_ID_EXISTS, client_order_id)
    return row is not None
