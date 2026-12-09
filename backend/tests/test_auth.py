"""Tests for Supabase ES256 JWKS JWT verification and /api/v1/auth/session."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest

from backend.auth.jwt import ALLOWED_JWT_ALGORITHM
from backend.config import get_settings, reset_settings
from backend.tests.conftest import (
    TEST_JWKS_URL,
    TEST_JWT_ISSUER,
    TEST_SUPABASE_URL,
    ECKeyPair,
    MockJWKSServer,
    generate_ec_keypair,
    make_alg_none_token,
    make_supabase_es256_jwt,
)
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


async def test_session_valid_es256_jwt_returns_user_profile(
    client: httpx.AsyncClient,
    primary_ec_keypair: ECKeyPair,
    mock_jwks: MockJWKSServer,
) -> None:
    """Valid ES256 Supabase JWT validates against cached JWKS and returns session info."""
    token = make_supabase_es256_jwt(
        primary_ec_keypair,
        sub="user-42",
        email="ops@example.com",
        role="authenticated",
    )
    first = await client.get("/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"})
    assert first.status_code == 200
    body = first.json()
    assert body["user_id"] == "user-42"
    assert body["email"] == "ops@example.com"
    assert body["role"] == "authenticated"
    assert "expires_at" in body

    second = await client.get("/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"})
    assert second.status_code == 200
    assert mock_jwks.fetch_count == 1


async def test_session_expired_token_returns_401(
    client: httpx.AsyncClient,
    primary_ec_keypair: ECKeyPair,
) -> None:
    """Expired ES256 JWT beyond 30s leeway returns 401 Token expired."""
    token = make_supabase_es256_jwt(primary_ec_keypair, exp_offset_sec=-120)
    response = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Token expired"


async def test_session_allows_token_within_30s_leeway(
    client: httpx.AsyncClient,
    primary_ec_keypair: ECKeyPair,
) -> None:
    """ES256 JWT within 30-second clock skew leeway stays accepted."""
    token = make_supabase_es256_jwt(primary_ec_keypair, exp_offset_sec=-10)
    response = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    assert response.json()["user_id"] == "user-123"


async def test_jwt_rejects_alg_none_and_hs256_tokens(
    client: httpx.AsyncClient,
    mock_jwks: MockJWKSServer,
) -> None:
    """Unsigned alg=none and HS256 downgrade tokens must fail with 401 without JWKS fetch."""
    alg_none = make_alg_none_token()
    hs256_token = jwt.encode(
        {
            "sub": "user-123",
            "aud": "authenticated",
            "iss": TEST_JWT_ISSUER,
            "role": "authenticated",
            "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
        },
        "symmetric-secret-32-chars-minimum",  # pragma: allowlist secret
        algorithm="HS256",
        headers={"kid": "kid-1"},
    )

    for bad_token in (alg_none, hs256_token):
        response = await client.get(
            "/api/v1/auth/session",
            headers={"Authorization": f"Bearer {bad_token}"},
        )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid token"

    assert mock_jwks.fetch_count == 0
    assert ALLOWED_JWT_ALGORITHM == "ES256"


async def test_jwt_rejects_wrong_ec_key_signature(client: httpx.AsyncClient) -> None:
    """Tokens signed with an untrusted ECC private key fail verification."""
    untrusted_key = generate_ec_keypair("kid-1")
    token = make_supabase_es256_jwt(untrusted_key)
    response = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


async def test_jwt_rejects_wrong_issuer_audience_role_and_missing_claims(
    client: httpx.AsyncClient,
    primary_ec_keypair: ECKeyPair,
) -> None:
    """Tokens with wrong iss/aud/role or missing sub/kid/exp are rejected with 401."""
    bad_tokens = (
        make_supabase_es256_jwt(primary_ec_keypair, issuer="https://evil.supabase.co/auth/v1"),
        make_supabase_es256_jwt(primary_ec_keypair, audience="anon"),
        make_supabase_es256_jwt(primary_ec_keypair, role="anon"),
        make_supabase_es256_jwt(primary_ec_keypair, role=None),
        make_supabase_es256_jwt(primary_ec_keypair, sub=None),
        make_supabase_es256_jwt(primary_ec_keypair, sub="   "),
        make_supabase_es256_jwt(primary_ec_keypair, include_exp=False),
        make_supabase_es256_jwt(primary_ec_keypair, include_kid=False),
    )

    for token in bad_tokens:
        response = await client.get(
            "/api/v1/auth/session",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid token"


async def test_jwks_key_rotation_refreshes_cache_for_new_kid(
    client: httpx.AsyncClient,
    primary_ec_keypair: ECKeyPair,
    mock_jwks: MockJWKSServer,
) -> None:
    """Unknown kid triggers a single forced JWKS refresh and validates rotated key."""
    token_v1 = make_supabase_es256_jwt(primary_ec_keypair, sub="user-v1")
    res_v1 = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token_v1}"}
    )
    assert res_v1.status_code == 200
    assert mock_jwks.fetch_count == 1

    rotated_keypair = generate_ec_keypair("kid-2")
    mock_jwks.keys = [primary_ec_keypair.public_jwk, rotated_keypair.public_jwk]

    token_v2 = make_supabase_es256_jwt(rotated_keypair, sub="user-v2")
    res_v2 = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token_v2}"}
    )
    assert res_v2.status_code == 200
    assert res_v2.json()["user_id"] == "user-v2"
    assert mock_jwks.fetch_count == 2

    res_v2_cached = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token_v2}"}
    )
    assert res_v2_cached.status_code == 200
    assert mock_jwks.fetch_count == 2


async def test_jwks_unavailable_fails_closed_with_503(
    client: httpx.AsyncClient,
    primary_ec_keypair: ECKeyPair,
    mock_jwks: MockJWKSServer,
) -> None:
    """When JWKS endpoint is unavailable, auth fails closed with 503."""
    mock_jwks.status_code = 502
    token = make_supabase_es256_jwt(primary_ec_keypair)
    response = await client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "Authentication service unavailable"


async def test_auth_failure_does_not_log_raw_token(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auth failure logs must never contain raw Bearer token contents."""
    recorded_warnings: list[dict[str, Any]] = []

    def _capture_warning(event: str, **kwargs: Any) -> None:
        recorded_warnings.append({"event": event, **kwargs})

    monkeypatch.setattr("backend.auth.jwt.logger.warning", _capture_warning)

    bad_token = "eyJhbGciOiJFUzI1NiIsImtpZCI6ImtpZC0xIn0.badpayload.badsignature"
    response = await client.get(
        "/api/v1/auth/session",
        headers={"Authorization": f"Bearer {bad_token}"},
    )
    assert response.status_code == 401
    assert recorded_warnings
    serialized = str(recorded_warnings)
    assert bad_token not in serialized


def test_settings_derives_jwks_and_issuer_without_jwt_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings works without SUPABASE_JWT_SECRET and fails closed on missing SUPABASE_URL."""
    monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
    monkeypatch.delenv("SUPABASE_JWKS_URL", raising=False)
    monkeypatch.setenv("SUPABASE_URL", f"{TEST_SUPABASE_URL}/")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "test-anon-key")  # pragma: allowlist secret
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "test-service-key")  # pragma: allowlist secret
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://test/fake")
    monkeypatch.setenv("APP_URL", "http://localhost:3000")
    reset_settings()

    settings = get_settings()
    assert settings.jwks_url == TEST_JWKS_URL
    assert settings.jwt_issuer == TEST_JWT_ISSUER
    assert settings.jwt_audience == "authenticated"

    for bad_url in ("", "REPLACE_ME"):
        monkeypatch.setenv("SUPABASE_URL", bad_url)
        reset_settings()
        with pytest.raises(ValueError, match=ReasonCode.MISSING_ENV.value):
            get_settings()
