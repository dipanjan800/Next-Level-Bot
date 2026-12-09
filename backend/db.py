"""Async PostgreSQL connection pool and parameterized query helpers for the backend.

Separate from worker/db.py per docs/ARCHITECTURE.md process separation.
All queries use asyncpg positional placeholders ($1, $2, ...) with explicit
5-second connect and command timeouts per docs/RULES.md Sections 4 and 8.
"""

from __future__ import annotations

import os
from typing import Any, Final, Literal

import asyncpg

from shared.constants.reason_codes import ReasonCode

__all__ = [
    "DB_COMMAND_TIMEOUT_SEC",
    "DB_CONNECT_TIMEOUT_SEC",
    "DB_ENV_VAR",
    "DEFAULT_POOL_MAX_SIZE",
    "DEFAULT_POOL_MIN_SIZE",
    "close_backend_pool",
    "execute",
    "fetch_all",
    "fetch_one",
    "fetch_val",
    "get_backend_pool",
    "init_backend_pool",
]

DEFAULT_POOL_MIN_SIZE = 1
DEFAULT_POOL_MAX_SIZE = 5
DB_CONNECT_TIMEOUT_SEC = 5.0
DB_COMMAND_TIMEOUT_SEC = 5.0
DB_STATEMENT_CACHE_SIZE = 0
DB_SSL_MODE: Final[Literal["require"]] = "require"
DB_ENV_VAR = "SUPABASE_DB_URL"
_PLACEHOLDER_DSN = "REPLACE_ME"

_pool: asyncpg.Pool[asyncpg.Record] | None = None


async def init_backend_pool(dsn: str | None = None) -> None:
    """Initialize the backend asyncpg connection pool from SUPABASE_DB_URL.

    Fails closed with ReasonCode.MISSING_ENV when the DSN is missing or a
    placeholder. Never includes the DSN or credentials in error messages.
    """
    global _pool
    if _pool is not None:
        return

    raw_dsn = dsn if dsn is not None else os.environ.get(DB_ENV_VAR, "")
    resolved_dsn = raw_dsn.strip()
    if not resolved_dsn or resolved_dsn == _PLACEHOLDER_DSN:
        raise RuntimeError(f"{ReasonCode.MISSING_ENV.value}: {DB_ENV_VAR} not set")

    try:
        _pool = await asyncpg.create_pool(
            dsn=resolved_dsn,
            min_size=DEFAULT_POOL_MIN_SIZE,
            max_size=DEFAULT_POOL_MAX_SIZE,
            timeout=DB_CONNECT_TIMEOUT_SEC,
            command_timeout=DB_COMMAND_TIMEOUT_SEC,
            ssl=DB_SSL_MODE,
            statement_cache_size=DB_STATEMENT_CACHE_SIZE,
        )
    except Exception as exc:
        _pool = None
        raise RuntimeError(
            f"Backend database pool initialization failed ({type(exc).__name__})"
        ) from None


def get_backend_pool() -> asyncpg.Pool[asyncpg.Record]:
    """Return the initialized backend asyncpg pool or fail closed."""
    if _pool is None:
        raise RuntimeError(
            "Backend database pool is not initialized; call init_backend_pool() first"
        )
    return _pool


async def close_backend_pool() -> None:
    """Gracefully close the backend asyncpg pool and clear the handle."""
    global _pool
    if _pool is None:
        return
    pool = _pool
    _pool = None
    await pool.close()


def _validate_query(query: str) -> None:
    """Ensure SQL query text is non-empty before execution."""
    if not query.strip():
        raise ValueError("SQL query must not be empty")


async def fetch_val(query: str, *args: object) -> Any:
    """Execute a parameterized query and return a single scalar value."""
    _validate_query(query)
    pool = get_backend_pool()
    async with pool.acquire(timeout=DB_CONNECT_TIMEOUT_SEC) as conn:
        return await conn.fetchval(query, *args, timeout=DB_COMMAND_TIMEOUT_SEC)


async def fetch_one(query: str, *args: object) -> asyncpg.Record | None:
    """Execute a parameterized query and return at most one record."""
    _validate_query(query)
    pool = get_backend_pool()
    async with pool.acquire(timeout=DB_CONNECT_TIMEOUT_SEC) as conn:
        return await conn.fetchrow(query, *args, timeout=DB_COMMAND_TIMEOUT_SEC)


async def fetch_all(query: str, *args: object) -> list[asyncpg.Record]:
    """Execute a parameterized query and return all matching records."""
    _validate_query(query)
    pool = get_backend_pool()
    async with pool.acquire(timeout=DB_CONNECT_TIMEOUT_SEC) as conn:
        return await conn.fetch(query, *args, timeout=DB_COMMAND_TIMEOUT_SEC)


async def execute(query: str, *args: object) -> str:
    """Execute a parameterized DDL/DML statement and return its status tag."""
    _validate_query(query)
    pool = get_backend_pool()
    async with pool.acquire(timeout=DB_CONNECT_TIMEOUT_SEC) as conn:
        return await conn.execute(query, *args, timeout=DB_COMMAND_TIMEOUT_SEC)
