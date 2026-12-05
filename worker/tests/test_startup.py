"""Mocked unit tests for fail-closed worker startup checks."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest

from shared.constants.reason_codes import ReasonCode
from worker import startup

_VALID_ENV: dict[str, str] = {
    "SUPABASE_DB_URL": "postgresql://u:dummy_pw@localhost/db",  # pragma: allowlist secret
    "DELTA_API_KEY": "delta_test_key_value",  # pragma: allowlist secret
    "DELTA_API_SECRET": "delta_test_secret_value",  # pragma: allowlist secret
}


def _set_valid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Populate all required startup environment variables."""
    for key, value in _VALID_ENV.items():
        monkeypatch.setenv(key, value)


@pytest.mark.parametrize("missing_var", startup.REQUIRED_ENV_VARS)
@pytest.mark.parametrize("bad_value", [None, "", "   ", "REPLACE_ME"])
async def test_missing_env_raises(
    monkeypatch: pytest.MonkeyPatch,
    missing_var: str,
    bad_value: str | None,
) -> None:
    """Missing, blank, or placeholder env vars fail closed with MISSING_ENV."""
    _set_valid_env(monkeypatch)
    if bad_value is None:
        monkeypatch.delenv(missing_var, raising=False)
    else:
        monkeypatch.setenv(missing_var, bad_value)

    with (
        patch("worker.startup.init_pool", new=AsyncMock()) as mock_init_pool,
        pytest.raises(RuntimeError) as exc_info,
    ):
        await startup.perform_startup_checks()

    message = str(exc_info.value)
    assert ReasonCode.MISSING_ENV in message
    assert missing_var in message
    assert "dummy_pw" not in message
    assert "delta_test_secret_value" not in message
    mock_init_pool.assert_not_awaited()


async def test_init_pool_called(monkeypatch: pytest.MonkeyPatch) -> None:
    """perform_startup_checks awaits init_pool after env validation succeeds."""
    _set_valid_env(monkeypatch)
    fetch_one_mock = AsyncMock(
        side_effect=[
            {"state": "NORMAL", "trading_halted": False, "halt_reason": None},
            {"config_version": "v1"},
            {"config_version": "v1"},
            {"config_version": "v1"},
        ]
    )

    with (
        patch("worker.startup.init_pool", new=AsyncMock()) as mock_init_pool,
        patch("worker.startup.fetch_one", new=fetch_one_mock),
    ):
        await startup.perform_startup_checks()

    mock_init_pool.assert_awaited_once()


async def test_system_state_halted_logs_warning_but_does_not_crash(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """HALTED system_state logs STARTUP_HALTED warning without crashing startup."""
    _set_valid_env(monkeypatch)
    caplog.set_level(logging.WARNING, logger="worker.startup")
    fetch_one_mock = AsyncMock(
        side_effect=[
            {
                "state": "HALTED_MANUAL",
                "trading_halted": True,
                "halt_reason": ReasonCode.MANUAL_HALT,
            },
            {"config_version": "v1"},
            {"config_version": "v1"},
            {"config_version": "v1"},
        ]
    )

    with (
        patch("worker.startup.init_pool", new=AsyncMock()),
        patch("worker.startup.fetch_one", new=fetch_one_mock),
    ):
        await startup.perform_startup_checks()

    assert any(
        record.levelno == logging.WARNING
        and "STARTUP_HALTED" in record.message
        and ReasonCode.MANUAL_HALT in record.message
        for record in caplog.records
    )


async def test_system_state_missing_row_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing singleton row in system_state fails closed with RuntimeError."""
    _set_valid_env(monkeypatch)
    fetch_one_mock = AsyncMock(return_value=None)

    with (
        patch("worker.startup.init_pool", new=AsyncMock()),
        patch("worker.startup.fetch_one", new=fetch_one_mock),
        pytest.raises(RuntimeError, match="system_state singleton row"),
    ):
        await startup.perform_startup_checks()


async def test_config_version_match_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """verify_config_versions succeeds when DB active versions match all 3 YAMLs."""
    _set_valid_env(monkeypatch)
    fetch_one_mock = AsyncMock(
        side_effect=[
            {"config_version": "v1"},
            {"config_version": "v1"},
            {"config_version": "v1"},
        ]
    )

    with patch("worker.startup.fetch_one", new=fetch_one_mock):
        await startup.verify_config_versions()

    assert fetch_one_mock.await_count == len(startup.MODES)


async def test_config_version_mismatch_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mismatched config_version fails fast with CONFIG_VERSION_MISMATCH."""
    _set_valid_env(monkeypatch)
    fetch_one_mock = AsyncMock(
        side_effect=[
            {"state": "NORMAL", "trading_halted": False, "halt_reason": None},
            {"config_version": "v99"},
            {"config_version": "v1"},
        ]
    )

    with (
        patch("worker.startup.init_pool", new=AsyncMock()),
        patch("worker.startup.fetch_one", new=fetch_one_mock),
        pytest.raises(RuntimeError) as exc_info,
    ):
        await startup.perform_startup_checks()

    assert ReasonCode.CONFIG_VERSION_MISMATCH in str(exc_info.value)
    assert "scalping" in str(exc_info.value)
    # Fail-fast: 1 query for system_state + 1 query for scalping (stopped before intraday/swing).
    assert fetch_one_mock.await_count == 2


async def test_no_active_config_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty config_versions for a mode fails closed with CONFIG_VERSION_MISMATCH."""
    _set_valid_env(monkeypatch)
    fetch_one_mock = AsyncMock(
        side_effect=[
            {"state": "NORMAL", "trading_halted": False, "halt_reason": None},
            None,
        ]
    )

    with (
        patch("worker.startup.init_pool", new=AsyncMock()),
        patch("worker.startup.fetch_one", new=fetch_one_mock),
        pytest.raises(RuntimeError) as exc_info,
    ):
        await startup.perform_startup_checks()

    assert ReasonCode.CONFIG_VERSION_MISMATCH in str(exc_info.value)
    assert "no active config" in str(exc_info.value)


async def test_success_returns_none(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Successful startup sequence logs startup_checks_passed and returns None."""
    _set_valid_env(monkeypatch)
    caplog.set_level(logging.INFO, logger="worker.startup")
    fetch_one_mock = AsyncMock(
        side_effect=[
            {"state": "NORMAL", "trading_halted": False, "halt_reason": None},
            {"config_version": "v1"},
            {"config_version": "v1"},
            {"config_version": "v1"},
        ]
    )

    with (
        patch("worker.startup.init_pool", new=AsyncMock()),
        patch("worker.startup.fetch_one", new=fetch_one_mock),
    ):
        await startup.perform_startup_checks()

    assert any("startup_checks_passed" in record.message for record in caplog.records)
