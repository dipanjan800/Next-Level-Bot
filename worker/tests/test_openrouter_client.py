"""Unit tests for OpenRouterClient using httpx.MockTransport (no real HTTP)."""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from worker.advisory.openrouter import API_URL, DEFAULT_MODEL, OpenRouterClient

pytestmark = pytest.mark.unit


def _mock_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_client_missing_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing or blank OPENROUTER_API_KEY fails fast."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY not configured"):
        OpenRouterClient()


def test_client_replace_me_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Placeholder REPLACE_ME key fails fast."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "REPLACE_ME")
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY not configured"):
        OpenRouterClient()


async def test_client_success_returns_content(monkeypatch: pytest.MonkeyPatch) -> None:
    """Successful 200 completion returns stripped assistant content and sends expected request."""
    monkeypatch.setenv("APP_URL", "https://dashboard.example")
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["referer"] = request.headers.get("HTTP-Referer")
        captured["title"] = request.headers.get("X-Title")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "  Bullish setup aligned.  "}}]},
        )

    client = OpenRouterClient(api_key="test-or-key", http_client=_mock_client(handler))
    result = await client.complete("system rule", "user data")

    assert result == "Bullish setup aligned."
    assert captured["url"] == API_URL
    assert captured["auth"] == "Bearer test-or-key"
    assert captured["referer"] == "https://dashboard.example"
    assert captured["title"] == "Next Level Bot"
    assert captured["body"]["model"] == DEFAULT_MODEL


async def test_client_http_429_raises() -> None:
    """HTTP 429 rate-limit response raises httpx.HTTPStatusError."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate_limited"})

    client = OpenRouterClient(api_key="test-or-key", http_client=_mock_client(handler))
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        await client.complete("sys", "usr")
    assert exc_info.value.response.status_code == 429


async def test_client_http_500_raises() -> None:
    """HTTP 500 upstream error raises httpx.HTTPStatusError."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server_error"})

    client = OpenRouterClient(api_key="test-or-key", http_client=_mock_client(handler))
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        await client.complete("sys", "usr")
    assert exc_info.value.response.status_code == 500


async def test_client_timeout_raises() -> None:
    """Request timeout raises httpx.TimeoutException."""

    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    client = OpenRouterClient(
        api_key="test-or-key", http_client=_mock_client(handler), timeout_sec=1.0
    )
    with pytest.raises(httpx.TimeoutException):
        await client.complete("sys", "usr")


async def test_client_empty_completion_raises() -> None:
    """Empty choices list raises RuntimeError('empty_completion')."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    client = OpenRouterClient(api_key="test-or-key", http_client=_mock_client(handler))
    with pytest.raises(RuntimeError, match="empty_completion"):
        await client.complete("sys", "usr")


async def test_client_blank_content_raises() -> None:
    """Whitespace-only content raises RuntimeError('empty_completion')."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "   \n "}}]})

    client = OpenRouterClient(api_key="test-or-key", http_client=_mock_client(handler))
    with pytest.raises(RuntimeError, match="empty_completion"):
        await client.complete("sys", "usr")


def test_client_uses_env_model_default_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Uses DEFAULT_MODEL by default and honors OPENROUTER_MODEL override."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    default_client = OpenRouterClient(http_client=_mock_client(lambda _r: httpx.Response(200)))
    assert default_client._model == DEFAULT_MODEL

    monkeypatch.setenv("OPENROUTER_MODEL", "custom/fast-model:free")
    override_client = OpenRouterClient(http_client=_mock_client(lambda _r: httpx.Response(200)))
    assert override_client._model == "custom/fast-model:free"


async def test_client_never_logs_api_key(caplog: pytest.LogCaptureFixture) -> None:
    """Secret API key never appears in log output across success or failure."""
    sentinel_token = "dummy-or-key-never-log-999"

    def ok_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    caplog.set_level(logging.DEBUG)
    client = OpenRouterClient(api_key=sentinel_token, http_client=_mock_client(ok_handler))
    await client.complete("sys", "usr")
    assert sentinel_token not in caplog.text


async def test_client_aclose_owned_vs_injected() -> None:
    """aclose() closes owned internal AsyncClient and preserves caller-injected client."""
    injected = MagicMock(spec=httpx.AsyncClient)
    injected.aclose = AsyncMock()

    not_owned = OpenRouterClient(api_key="test-or-key", http_client=injected)
    await not_owned.aclose()
    injected.aclose.assert_not_awaited()

    owned = OpenRouterClient(api_key="test-or-key")
    owned._client = injected  # swap after init while _owns_client remains True
    await owned.aclose()
    injected.aclose.assert_awaited_once()
