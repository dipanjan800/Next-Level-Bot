"""Tests for CORS enforcement, HTTP security headers, and exception redaction."""

from __future__ import annotations

import httpx
import pytest

from backend.config import reset_settings
from backend.main import app
from backend.middleware.security import API_CSP, DOCS_CSP


async def test_security_headers_on_health_and_api_responses(client: httpx.AsyncClient) -> None:
    """Every API and health response includes nosniff, DENY, no-referrer, and strict CSP."""
    for path in ("/health", "/api/v1/auth/session"):
        response = await client.get(path)
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["content-security-policy"] == API_CSP
        assert "strict-transport-security" not in response.headers


async def test_docs_uses_swagger_compatible_csp(client: httpx.AsyncClient) -> None:
    """Swagger UI routes use DOCS_CSP instead of blocking jsdelivr assets."""
    response = await client.get("/docs")
    assert response.status_code == 200
    assert response.headers["content-security-policy"] == DOCS_CSP
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_hsts_enabled_for_https_or_production(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strict-Transport-Security is emitted when APP_URL is HTTPS or ENV is production."""
    monkeypatch.setenv("APP_URL", "https://bot.example.com")
    monkeypatch.setenv("ENV", "production")
    reset_settings()

    response = await client.get("/health")
    assert response.status_code == 200
    assert response.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"


async def test_cors_allows_exact_app_url_and_blocks_unknown_origin(
    client: httpx.AsyncClient,
) -> None:
    """CORS permits only APP_URL origin and rejects external origins."""
    allowed = await client.options(
        "/api/v1/auth/session",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization",
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"

    denied = await client.options(
        "/api/v1/auth/session",
        headers={
            "Origin": "https://evil.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers


async def test_debug_disabled_and_500_hides_stack_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FastAPI debug mode stays False and unhandled errors return generic 500 JSON."""
    assert app.debug is False

    monkeypatch.setenv(
        "SUPABASE_JWT_SECRET",
        "test-secret-32-chars-minimum-for-hs256",  # pragma: allowlist secret
    )
    monkeypatch.setenv("APP_URL", "http://localhost:3000")
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://test/fake")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "test-anon-key")  # pragma: allowlist secret
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "test-service-key")  # pragma: allowlist secret
    reset_settings()

    def _boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("secret_internal_stack_detail")

    monkeypatch.setattr("backend.auth.jwt.verify_supabase_jwt", _boom)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get(
            "/api/v1/auth/session",
            headers={"Authorization": "Bearer trigger-boom"},
        )

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "secret_internal_stack_detail" not in response.text
    assert "Traceback" not in response.text
