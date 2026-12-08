"""Provider-agnostic async LLM client ABC and sequential fallback chain."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from shared.logging_config import get_logger
from shared.schemas.aliases import LLMProvider

__all__ = ["ChainedLLMClient", "LLMClient"]

logger = get_logger(__name__)


class LLMClient(ABC):
    """Abstract async chat-completion client with provider attribution and cleanup."""

    @property
    @abstractmethod
    def provider_name(self) -> LLMProvider:
        """Return canonical LLMProvider literal identifier."""

    @abstractmethod
    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Generate one assistant completion from system and user prompts."""

    @abstractmethod
    async def aclose(self) -> None:
        """Release any owned network resources."""


class ChainedLLMClient(LLMClient):
    """Sequential fallback chain across multiple LLMClient instances."""

    def __init__(self, providers: Sequence[LLMClient]) -> None:
        if not providers:
            raise ValueError("providers must be non-empty")
        self._providers = list(providers)
        self._last_provider_used: LLMProvider | None = None

    @property
    def provider_name(self) -> LLMProvider:
        """Return last successful provider, defaulting to the primary provider before calls."""
        return self._last_provider_used or self._providers[0].provider_name

    @property
    def last_provider_used(self) -> LLMProvider | None:
        """Return canonical provider literal for the most recent successful completion."""
        return self._last_provider_used

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Try providers in order, returning first success or raising all_providers_failed."""
        last_error: Exception | None = None
        for provider in self._providers:
            try:
                content = await provider.complete(system_prompt, user_prompt)
                self._last_provider_used = provider.provider_name
                return content
            except Exception as exc:
                logger.warning(
                    "provider_failed",
                    provider=provider.provider_name,
                    error_type=type(exc).__name__,
                )
                last_error = exc
        raise RuntimeError("all_providers_failed") from last_error

    async def aclose(self) -> None:
        """Close every provider cleanly, isolating individual close errors."""
        for provider in self._providers:
            try:
                await provider.aclose()
            except Exception as exc:
                logger.warning(
                    "provider_aclose_failed",
                    provider=provider.provider_name,
                    error_type=type(exc).__name__,
                )
