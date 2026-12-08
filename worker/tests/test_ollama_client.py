"""Unit tests for OllamaClient using httpx.MockTransport (no live Ollama required)."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from worker.advisory.ollama import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_OLLAMA_HOST,
    DEFAULT_OLLAMA_MODEL,
    OllamaClient,
)

pytestmark = pytest.mark.unit


def _mock_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_ollama_default_host_is_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default host resolves to http://localhost:11434 when OLLAMA_HOST is unset."""
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    client = OllamaClient(http_client=_mock_client(lambda _r: httpx.Response(200)))
    assert client._host == DEFAULT_OLLAMA_HOST
    assert client.provider_name == "ollama"


def test_ollama_env_host_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """OLLAMA_HOST override strips trailing slash cleanly."""
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11435/")
    client = OllamaClient(http_client=_mock_client(lambda _r: httpx.Response(200)))
    assert client._host == "http://127.0.0.1:11435"


def test_ollama_default_and_env_model_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Defaults to llama3.2:3b and honors OLLAMA_MODEL override."""
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    default_client = OllamaClient(http_client=_mock_client(lambda _r: httpx.Response(200)))
    assert default_client._model == DEFAULT_OLLAMA_MODEL

    monkeypatch.setenv("OLLAMA_MODEL", "mistral:7b")
    override_client = OllamaClient(http_client=_mock_client(lambda _r: httpx.Response(200)))
    assert override_client._model == "mistral:7b"


async def test_ollama_success_returns_content_and_payload_shape() -> None:
    """POST /api/chat sends stream=false, temperature, num_predict=600, and parses content."""
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": "  Local bear view.  "}},
        )

    client = OllamaClient(http_client=_mock_client(handler))
    result = await client.complete("sys rule", "user prompt")

    assert result == "Local bear view."
    assert captured["url"] == f"{DEFAULT_OLLAMA_HOST}/api/chat"
    assert captured["body"]["model"] == DEFAULT_OLLAMA_MODEL
    assert captured["body"]["stream"] is False
    assert captured["body"]["options"] == {
        "temperature": 0.3,
        "num_predict": DEFAULT_MAX_TOKENS,
    }
    assert captured["body"]["messages"] == [
        {"role": "system", "content": "sys rule"},
        {"role": "user", "content": "user prompt"},
    ]


async def test_ollama_http_500_raises() -> None:
    """HTTP 500 from Ollama raises httpx.HTTPStatusError."""
    client = OllamaClient(http_client=_mock_client(lambda _r: httpx.Response(500)))
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        await client.complete("sys", "usr")
    assert exc_info.value.response.status_code == 500


async def test_ollama_timeout_raises() -> None:
    """Request timeout raises httpx.TimeoutException."""

    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("ollama timeout")

    client = OllamaClient(http_client=_mock_client(handler), timeout_sec=1.0)
    with pytest.raises(httpx.TimeoutException):
        await client.complete("sys", "usr")


async def test_ollama_malformed_and_blank_response_raise() -> None:
    """Malformed message JSON or blank content raises RuntimeError('empty_completion')."""
    malformed = OllamaClient(http_client=_mock_client(lambda _r: httpx.Response(200, json={})))
    with pytest.raises(RuntimeError, match="empty_completion"):
        await malformed.complete("sys", "usr")

    blank = OllamaClient(
        http_client=_mock_client(
            lambda _r: httpx.Response(200, json={"message": {"content": "   "}})
        )
    )
    with pytest.raises(RuntimeError, match="empty_completion"):
        await blank.complete("sys", "usr")


async def test_ollama_aclose_owned_vs_injected() -> None:
    """aclose() closes owned internal AsyncClient and leaves injected client open."""
    injected = MagicMock(spec=httpx.AsyncClient)
    injected.aclose = AsyncMock()

    not_owned = OllamaClient(http_client=injected)
    await not_owned.aclose()
    injected.aclose.assert_not_awaited()

    owned = OllamaClient()
    owned._client = injected  # swap after init while _owns_client stays True
    await owned.aclose()
    injected.aclose.assert_awaited_once()
