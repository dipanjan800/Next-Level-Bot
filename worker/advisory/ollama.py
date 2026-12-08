"""Local Ollama /api/chat async fallback client.

TODO: Verify against real Ollama before Phase 15 dry-run.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from shared.logging_config import get_logger
from shared.schemas.aliases import LLMProvider
from worker.advisory.provider import LLMClient

__all__ = [
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_OLLAMA_HOST",
    "DEFAULT_OLLAMA_MODEL",
    "DEFAULT_TIMEOUT_SEC",
    "OllamaClient",
]

DEFAULT_OLLAMA_HOST = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "llama3.2:3b"
DEFAULT_TIMEOUT_SEC = 30.0
DEFAULT_MAX_TOKENS = 600
_TEMPERATURE = 0.3

logger = get_logger(__name__)


class OllamaClient(LLMClient):
    """Async Ollama /api/chat client.

    TODO: Verify against real Ollama before Phase 15 dry-run.
    """

    def __init__(
        self,
        host: str | None = None,
        model: str | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        num_predict: int | None = None,
    ) -> None:
        raw_host = host if host is not None else os.environ.get("OLLAMA_HOST", "").strip()
        self._host = (raw_host or DEFAULT_OLLAMA_HOST).rstrip("/")
        if not self._host:
            raise ValueError("OLLAMA_HOST is empty")

        raw_model = model if model is not None else os.environ.get("OLLAMA_MODEL", "").strip()
        self._model = (raw_model or DEFAULT_OLLAMA_MODEL).strip()
        if not self._model:
            raise ValueError("OLLAMA_MODEL is empty")

        self._owns_client = http_client is None
        self._client = (
            http_client if http_client is not None else httpx.AsyncClient(timeout=timeout_sec)
        )
        self._timeout_sec = timeout_sec

        if num_predict is not None:
            self._num_predict = num_predict
        else:
            raw_predict = os.environ.get("OLLAMA_NUM_PREDICT", "").strip()
            self._num_predict = int(raw_predict) if raw_predict else DEFAULT_MAX_TOKENS
        if self._num_predict <= 0:
            raise ValueError("num_predict must be > 0")

    @property
    def provider_name(self) -> LLMProvider:
        """Return canonical Ollama provider identifier."""
        return "ollama"

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Send non-streaming POST /api/chat request and return stripped assistant content."""
        url = f"{self._host}/api/chat"
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "options": {
                "temperature": _TEMPERATURE,
                "num_predict": self._num_predict,
            },
        }

        response = await self._client.post(url, json=body, timeout=self._timeout_sec)
        response.raise_for_status()

        data = response.json()
        try:
            content = data["message"]["content"]
        except (KeyError, TypeError):
            raise RuntimeError("empty_completion: malformed Ollama response") from None

        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("empty_completion: blank content")

        return content.strip()

    async def aclose(self) -> None:
        """Close internal httpx.AsyncClient only if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()
