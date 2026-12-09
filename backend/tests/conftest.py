"""Shared pytest fixtures, ephemeral ECC P-256 keys, and mock JWKS helpers."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from backend.auth.jwt import reset_jwks_cache, set_jwks_http_client
from backend.config import reset_settings
from backend.main import app

TEST_SUPABASE_URL = "https://ytdadtqkgxyopalcahao.supabase.co"
TEST_JWKS_URL = f"{TEST_SUPABASE_URL}/auth/v1/.well-known/jwks.json"
TEST_JWT_ISSUER = f"{TEST_SUPABASE_URL}/auth/v1"


@dataclass(slots=True)
class ECKeyPair:
    """Ephemeral ECC P-256 private key and corresponding JWK public representation."""

    kid: str
    private_key: ec.EllipticCurvePrivateKey
    public_jwk: dict[str, Any]


def generate_ec_keypair(kid: str = "kid-1") -> ECKeyPair:
    """Generate an ephemeral ECC P-256 keypair suitable for ES256 JWT signing."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk_dict = ECAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk_dict["kid"] = kid
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "ES256"
    return ECKeyPair(kid=kid, private_key=private_key, public_jwk=jwk_dict)


@dataclass(slots=True)
class MockJWKSServer:
    """Controllable in-memory mock JWKS state served via httpx.MockTransport."""

    keys: list[dict[str, Any]]
    status_code: int = 200
    fetch_count: int = 0

    def build_client(self) -> httpx.AsyncClient:
        """Create an httpx.AsyncClient backed by a mock JWKS transport."""

        def _handler(request: httpx.Request) -> httpx.Response:
            self.fetch_count += 1
            if str(request.url) != TEST_JWKS_URL:
                return httpx.Response(status_code=404, json={"error": "not found"})
            if self.status_code != 200:
                return httpx.Response(status_code=self.status_code, json={"error": "jwks error"})
            return httpx.Response(status_code=200, json={"keys": self.keys})

        return httpx.AsyncClient(transport=httpx.MockTransport(_handler))


def make_supabase_es256_jwt(
    keypair: ECKeyPair,
    *,
    sub: str | None = "user-123",
    email: str | None = "trader@example.com",
    role: str | None = "authenticated",
    audience: str | None = "authenticated",
    issuer: str | None = TEST_JWT_ISSUER,
    exp_offset_sec: int = 3600,
    include_exp: bool = True,
    include_kid: bool = True,
) -> str:
    """Build an ES256 Supabase-compatible JWT signed with an ephemeral ECC key."""
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "iat": int(now.timestamp()),
    }
    if role is not None:
        payload["role"] = role
    if sub is not None:
        payload["sub"] = sub
    if email is not None:
        payload["email"] = email
    if audience is not None:
        payload["aud"] = audience
    if issuer is not None:
        payload["iss"] = issuer
    if include_exp:
        payload["exp"] = int((now + timedelta(seconds=exp_offset_sec)).timestamp())

    headers: dict[str, str] = {"kid": keypair.kid} if include_kid else {}
    return jwt.encode(payload, keypair.private_key, algorithm="ES256", headers=headers)


def make_alg_none_token(sub: str = "user-123") -> str:
    """Build an unsigned alg=none JWT to verify algorithm downgrade rejection."""
    header = {"alg": "none", "typ": "JWT", "kid": "kid-1"}
    exp = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())
    payload = {
        "sub": sub,
        "aud": "authenticated",
        "iss": TEST_JWT_ISSUER,
        "role": "authenticated",
        "exp": exp,
    }

    def _b64url(data: dict[str, Any]) -> str:
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    return f"{_b64url(header)}.{_b64url(payload)}."


@pytest.fixture(autouse=True)
def reset_settings_and_jwks_fixture() -> Iterator[None]:
    """Reset cached Settings and JWKS state before and after every test."""
    reset_settings()
    reset_jwks_cache()
    set_jwks_http_client(None)
    yield
    reset_settings()
    reset_jwks_cache()
    set_jwks_http_client(None)


@pytest.fixture
def primary_ec_keypair() -> ECKeyPair:
    """Provide the default ephemeral ECC P-256 keypair for auth tests."""
    return generate_ec_keypair("kid-1")


@pytest.fixture
async def mock_jwks(primary_ec_keypair: ECKeyPair) -> AsyncIterator[MockJWKSServer]:
    """Provide an offline mock JWKS HTTP server injected into backend.auth.jwt."""
    server = MockJWKSServer(keys=[primary_ec_keypair.public_jwk])
    http_client = server.build_client()
    set_jwks_http_client(http_client)
    try:
        yield server
    finally:
        set_jwks_http_client(None)
        await http_client.aclose()


@pytest.fixture
async def client(
    monkeypatch: pytest.MonkeyPatch,
    mock_jwks: MockJWKSServer,  # noqa: ARG001
) -> AsyncIterator[httpx.AsyncClient]:
    """Async HTTP test client backed by ASGITransport and offline mock JWKS."""
    monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
    monkeypatch.delenv("SUPABASE_JWKS_URL", raising=False)
    monkeypatch.setenv("APP_URL", "http://localhost:3000")
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://test/fake")
    monkeypatch.setenv("SUPABASE_URL", TEST_SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_ANON_KEY", "test-anon-key")  # pragma: allowlist secret
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "test-service-key")  # pragma: allowlist secret
    monkeypatch.setenv("ENV", "development")
    reset_settings()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
