"""Unit tests for worker.db asyncpg pool and parameterized query helpers."""

from __future__ import annotations

from collections.abc import Iterator
from types import TracebackType
from unittest.mock import AsyncMock, MagicMock, patch

import asyncpg
import pytest

from shared.constants.reason_codes import ReasonCode
from worker import db

_FAKE_DSN = "postgresql://user:dummy_pw@localhost:5432/postgres"  # pragma: allowlist secret


class _AcquireCtx:
    """Async context manager yielding a mocked asyncpg connection."""

    def __init__(self, conn: MagicMock) -> None:
        self._conn = conn

    async def __aenter__(self) -> MagicMock:
        return self._conn

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None


def _make_mock_pool(
    conn: MagicMock | None = None,
) -> tuple[MagicMock, MagicMock, MagicMock]:
    """Build a mocked asyncpg pool, connection, and Record instance."""
    fake_row = MagicMock(spec=asyncpg.Record)
    mock_conn = conn or MagicMock()
    mock_conn.fetchval = AsyncMock(return_value=1)
    mock_conn.fetchrow = AsyncMock(return_value=fake_row)
    mock_conn.fetch = AsyncMock(return_value=[fake_row])
    mock_conn.execute = AsyncMock(return_value="UPDATE 1")

    mock_pool = MagicMock()
    mock_pool.acquire = MagicMock(return_value=_AcquireCtx(mock_conn))
    mock_pool.close = AsyncMock(return_value=None)
    return mock_pool, mock_conn, fake_row


@pytest.fixture(autouse=True)
def _reset_pool_state() -> Iterator[None]:
    """Ensure global pool state stays isolated across tests."""
    db._pool = None
    yield
    db._pool = None


async def test_init_pool_missing_env_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing SUPABASE_DB_URL raises RuntimeError prefixed with MISSING_ENV."""
    monkeypatch.delenv(db.DB_ENV_VAR, raising=False)
    with pytest.raises(RuntimeError, match=ReasonCode.MISSING_ENV):
        await db.init_pool()


async def test_init_pool_placeholder_env_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Placeholder REPLACE_ME value fails closed with MISSING_ENV."""
    monkeypatch.setenv(db.DB_ENV_VAR, "REPLACE_ME")
    with pytest.raises(RuntimeError, match=ReasonCode.MISSING_ENV):
        await db.init_pool()


async def test_init_pool_calls_create_pool_with_expected_kwargs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """init_pool reads SUPABASE_DB_URL from os.environ and applies safety limits."""
    monkeypatch.setenv(db.DB_ENV_VAR, _FAKE_DSN)
    mock_pool, _, _ = _make_mock_pool()

    with patch("worker.db.asyncpg.create_pool", new=AsyncMock(return_value=mock_pool)) as create:
        await db.init_pool()

    create.assert_awaited_once_with(
        dsn=_FAKE_DSN,
        min_size=db.DEFAULT_POOL_MIN_SIZE,
        max_size=db.DEFAULT_POOL_MAX_SIZE,
        timeout=db.DB_CONNECT_TIMEOUT_SEC,
        command_timeout=db.DB_COMMAND_TIMEOUT_SEC,
        ssl=db.DB_SSL_MODE,
        statement_cache_size=db.DB_STATEMENT_CACHE_SIZE,
    )
    assert db.get_pool() is mock_pool


async def test_init_pool_redacts_dsn_on_connect_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pool creation failures never leak the DSN or password in exceptions."""
    monkeypatch.setenv(db.DB_ENV_VAR, _FAKE_DSN)
    failing_create = AsyncMock(side_effect=OSError(f"could not connect to {_FAKE_DSN}"))

    with (
        patch("worker.db.asyncpg.create_pool", new=failing_create),
        pytest.raises(RuntimeError) as exc_info,
    ):
        await db.init_pool()

    assert "OSError" in str(exc_info.value)
    assert "dummy_pw" not in str(exc_info.value)
    assert _FAKE_DSN not in str(exc_info.value)
    assert exc_info.value.__cause__ is None


def test_get_pool_before_init_raises() -> None:
    """get_pool fails closed when called before init_pool()."""
    with pytest.raises(RuntimeError, match="not initialized"):
        db.get_pool()


async def test_close_pool_closes_and_clears_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    """close_pool awaits pool.close() and resets the global pool to None."""
    monkeypatch.setenv(db.DB_ENV_VAR, _FAKE_DSN)
    mock_pool, _, _ = _make_mock_pool()

    with patch("worker.db.asyncpg.create_pool", new=AsyncMock(return_value=mock_pool)):
        await db.init_pool()

    await db.close_pool()
    mock_pool.close.assert_awaited_once()
    with pytest.raises(RuntimeError, match="not initialized"):
        db.get_pool()


async def test_fetch_helpers_forward_parameterized_queries_and_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """fetch_val/fetch_one/fetch_all/execute forward SQL placeholders and args untouched."""
    monkeypatch.setenv(db.DB_ENV_VAR, _FAKE_DSN)
    mock_pool, mock_conn, fake_row = _make_mock_pool()

    with patch("worker.db.asyncpg.create_pool", new=AsyncMock(return_value=mock_pool)):
        await db.init_pool()

    scalar = await db.fetch_val("SELECT COUNT(*) FROM trades WHERE symbol = $1", "ETHUSD")
    one = await db.fetch_one("SELECT id, state FROM system_state WHERE id = $1", 1)
    many = await db.fetch_all(
        "SELECT id FROM decisions WHERE symbol = $1 AND mode = $2", "ETHUSD", "intraday"
    )
    status = await db.execute("UPDATE system_state SET state = $1 WHERE id = $2", "NORMAL", 1)

    assert scalar == 1
    assert one is fake_row
    assert many == [fake_row]
    assert status == "UPDATE 1"

    mock_conn.fetchval.assert_awaited_once_with(
        "SELECT COUNT(*) FROM trades WHERE symbol = $1",
        "ETHUSD",
        timeout=db.DB_COMMAND_TIMEOUT_SEC,
    )
    mock_conn.fetchrow.assert_awaited_once_with(
        "SELECT id, state FROM system_state WHERE id = $1",
        1,
        timeout=db.DB_COMMAND_TIMEOUT_SEC,
    )
    mock_conn.fetch.assert_awaited_once_with(
        "SELECT id FROM decisions WHERE symbol = $1 AND mode = $2",
        "ETHUSD",
        "intraday",
        timeout=db.DB_COMMAND_TIMEOUT_SEC,
    )
    mock_conn.execute.assert_awaited_once_with(
        "UPDATE system_state SET state = $1 WHERE id = $2",
        "NORMAL",
        1,
        timeout=db.DB_COMMAND_TIMEOUT_SEC,
    )


async def test_parameterized_query_rejects_empty_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """Blank queries fail closed and parameterized args with SQL characters stay unbound."""
    monkeypatch.setenv(db.DB_ENV_VAR, _FAKE_DSN)
    mock_pool, mock_conn, _ = _make_mock_pool()

    with patch("worker.db.asyncpg.create_pool", new=AsyncMock(return_value=mock_pool)):
        await db.init_pool()

    with pytest.raises(ValueError, match="empty"):
        await db.execute("   ")

    # Verify untrusted arg containing SQL syntax is forwarded strictly as a bound parameter.
    injection_arg = "'; DROP TABLE trades; --"
    query = "SELECT id FROM trades WHERE client_order_id = $1"
    await db.fetch_one(query, injection_arg)
    passed_query = mock_conn.fetchrow.call_args.args[0]
    assert "$1" in passed_query
    assert injection_arg not in passed_query
    assert mock_conn.fetchrow.call_args.args[1] == injection_arg
