"""Tests for Supabase JWT validation, fail-closed config, and /api/v1/auth/session."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from backend.config import get_settings, reset_settings
from backend.tests.conftest import make_alg_none_token, make_supabase_jwt
from shared.constants.reason_codes import ReasonCode


async def test_session_missing_authorization_returns_401(client: httpx.AsyncClient) -> None:
    """Missing Authorization header must return 401 (never 422)."""
    response = await client.get("/api/v1/auth/session")
    assert response.status_code == 401
    assert response.headers.get("www-authenticate") == "Bearer"


async def test_session_malformed_bearer_returns_401(client: httpx.AsyncClient) -> None:
    """Non-Bearer authorization schemes are rejected with 401."""
    response = await client.get("/api/v1/auth/session", headers={"Authorization": "Basic abc123"})
    assert response.status_code == 401
    assert response.headers.get("www-authenticate") == "Bearer"


async def test_session_expired_token_returns_401(client: httpx.AsyncClient) -> None:
    """Expired JWT beyond 30s leeway returns 401 Token expired."""
    token = make_supabase_jwt(exp_offset_sec=-120)
    response = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Token expired"


async def test_session_allows_token_within_30s_leeway(client: httpx.AsyncClient) -> None:
    """JWT within the 30-second clock skew leeway stays accepted."""
    token = make_supabase_jwt(exp_offset_sec=-10)
    response = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    assert response.json()["user_id"] == "user-123"


async def test_jwt_rejects_alg_none_token(client: httpx.AsyncClient) -> None:
    """Unsigned alg=none JWTs must fail validation with 401."""
    token = make_alg_none_token()
    response = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


async def test_jwt_rejects_wrong_secret_wrong_audience_and_missing_sub(
    client: httpx.AsyncClient,
) -> None:
    """Tokens with wrong signature, audience, or missing sub claim are rejected."""
    wrong_secret = make_supabase_jwt(
        secret="different-secret-32-chars-minimum-here"  # pragma: allowlist secret
    )
    wrong_aud = make_supabase_jwt(audience="anon")
    missing_sub = make_supabase_jwt(sub=None)

    for token in (wrong_secret, wrong_aud, missing_sub):
        response = await client.get(
            "/api/v1/auth/session",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401


async def test_session_valid_jwt_returns_user_profile(client: httpx.AsyncClient) -> None:
    """Valid Supabase JWT returns decoded user id, email, role, and expires_at."""
    token = make_supabase_jwt(sub="user-42", email="ops@example.com", role="service_role")
    response = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == "user-42"
    assert body["email"] == "ops@example.com"
    assert body["role"] == "service_role"
    assert "expires_at" in body


async def test_auth_failure_does_not_log_raw_token(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auth failure logs must never contain raw Bearer token contents."""
    recorded_warnings: list[dict[str, Any]] = []

    def _capture_warning(event: str, **kwargs: Any) -> None:
        recorded_warnings.append({"event": event, **kwargs})

    monkeypatch.setattr("backend.auth.jwt.logger.warning", _capture_warning)

    bad_token = "eyJhbGciOiJIUzI1NiJ9.badpayload.badsignature"
    response = await client.get(
        "/api/v1/auth/session",
        headers={"Authorization": f"Bearer {bad_token}"},
    )
    assert response.status_code == 401
    assert recorded_warnings
    serialized = str(recorded_warnings)
    assert bad_token not in serialized


def test_settings_fails_closed_when_jwt_secret_missing_or_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings validation fails closed with MISSING_ENV on blank or placeholder secret."""
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "test-anon-key")  # pragma: allowlist secret
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "test-service-key")  # pragma: allowlist secret
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://test/fake")
    monkeypatch.setenv("APP_URL", "http://localhost:3000")

    for bad_secret in ("", "REPLACE_ME"):
        monkeypatch.setenv("SUPABASE_JWT_SECRET", bad_secret)
        reset_settings()
        with pytest.raises(ValueError, match=ReasonCode.MISSING_ENV.value):
            get_settings()
