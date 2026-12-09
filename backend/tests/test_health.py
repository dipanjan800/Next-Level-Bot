"""Tests for public health and OpenAPI documentation routes."""

from __future__ import annotations

import httpx


async def test_health_returns_ok(client: httpx.AsyncClient) -> None:
    """GET /health returns 200 ok payload with zero auth or DB dependency."""
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


async def test_health_ignores_invalid_bearer_header(client: httpx.AsyncClient) -> None:
    """GET /health remains public even if a stale Bearer token is attached."""
    response = await client.get("/health", headers={"Authorization": "Bearer not-a-jwt"})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_docs_and_openapi_accessible(client: httpx.AsyncClient) -> None:
    """Swagger UI and OpenAPI schema remain publicly reachable."""
    docs_response = await client.get("/docs")
    assert docs_response.status_code == 200
    assert "SwaggerUIBundle" in docs_response.text

    schema_response = await client.get("/openapi.json")
    assert schema_response.status_code == 200
    assert schema_response.json()["info"]["title"] == "Next Level Bot API"
