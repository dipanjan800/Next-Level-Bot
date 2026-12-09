"""Shared pytest fixtures and Supabase JWT builders for backend tests."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest

from backend.config import reset_settings
from backend.main import app

TEST_JWT_SECRET = "test-secret-32-chars-minimum-for-hs256"  # pragma: allowlist secret


@pytest.fixture(autouse=True)
def reset_settings_fixture() -> Iterator[None]:
    """Reset cached Settings before and after each test."""
    reset_settings()
    yield
    reset_settings()


def make_supabase_jwt(
    *,
    secret: str = TEST_JWT_SECRET,
    sub: str | None = "user-123",
    email: str | None = "trader@example.com",
    role: str = "authenticated",
    audience: str | None = "authenticated",
    exp_offset_sec: int = 3600,
    include_exp: bool = True,
) -> str:
    """Build an HS256 Supabase-compatible JWT for offline auth tests."""
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "iat": int(now.timestamp()),
        "role": role,
    }
    if sub is not None:
        payload["sub"] = sub
    if email is not None:
        payload["email"] = email
    if audience is not None:
        payload["aud"] = audience
    if include_exp:
        payload["exp"] = int((now + timedelta(seconds=exp_offset_sec)).timestamp())

    return jwt.encode(payload, secret, algorithm="HS256")


def make_alg_none_token(sub: str = "user-123") -> str:
    """Build an unsigned alg=none JWT to verify algorithm downgrade rejection."""
    header = {"alg": "none", "typ": "JWT"}
    exp = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())
    payload = {"sub": sub, "aud": "authenticated", "exp": exp}

    def _b64url(data: dict[str, Any]) -> str:
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    return f"{_b64url(header)}.{_b64url(payload)}."


@pytest.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    """Async HTTP test client backed by ASGITransport (no lifespan or DB pool)."""
    monkeypatch.setenv("SUPABASE_JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("APP_URL", "http://localhost:3000")
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://test/fake")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "test-anon-key")  # pragma: allowlist secret
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "test-service-key")  # pragma: allowlist secret
    monkeypatch.setenv("ENV", "development")
    reset_settings()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
