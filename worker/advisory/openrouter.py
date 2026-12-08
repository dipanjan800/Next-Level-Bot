"""Async OpenRouter HTTP client with per-request timeouts and strict secret hygiene."""

from __future__ import annotations

import os
from typing import Any

import httpx

from shared.logging_config import get_logger
from shared.schemas.aliases import LLMProvider
from worker.advisory.provider import LLMClient

__all__ = [
    "API_URL",
    "DEFAULT_MODEL",
    "DEFAULT_TIMEOUT_SEC",
    "OpenRouterClient",
]

DEFAULT_MODEL = "meta-llama/llama-3.3-70b-instruct:free"
DEFAULT_TIMEOUT_SEC = 30.0
API_URL = "https://openrouter.ai/api/v1/chat/completions"

_DEFAULT_REFERER = "http://localhost:3000"
_TITLE = "Next Level Bot"
_TEMPERATURE = 0.3
_MAX_TOKENS = 600
_PLACEHOLDER_KEY = "REPLACE_ME"

logger = get_logger(__name__)


class OpenRouterClient(LLMClient):
    """Async OpenRouter chat-completions client with injectable httpx.AsyncClient."""

    @property
    def provider_name(self) -> LLMProvider:
        """Return canonical OpenRouter provider identifier."""
        return "openrouter"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    ) -> None:
        raw_key = api_key if api_key is not None else os.environ.get("OPENROUTER_API_KEY", "")
        self._api_key = raw_key.strip()
        if not self._api_key or self._api_key == _PLACEHOLDER_KEY:
            raise RuntimeError("OPENROUTER_API_KEY not configured")

        raw_model = (
            model
            if model is not None
            else (os.environ.get("OPENROUTER_MODEL", "").strip() or DEFAULT_MODEL)
        )
        self._model = raw_model.strip()
        if not self._model:
            raise RuntimeError("OPENROUTER_MODEL is empty")

        self._owns_client = http_client is None
        self._client = (
            http_client if http_client is not None else httpx.AsyncClient(timeout=timeout_sec)
        )
        self._timeout_sec = timeout_sec

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Send one chat completion request to OpenRouter and return stripped assistant text."""
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": os.environ.get("APP_URL", _DEFAULT_REFERER),
            "X-Title": _TITLE,
        }
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": _TEMPERATURE,
            "max_tokens": _MAX_TOKENS,
        }

        response = await self._client.post(
            API_URL,
            json=body,
            headers=headers,
            timeout=self._timeout_sec,
        )
        response.raise_for_status()

        data = response.json()
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("empty_completion: malformed response") from None

        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("empty_completion: blank content")

        return content.strip()

    async def aclose(self) -> None:
        """Close the internal httpx.AsyncClient only if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()
