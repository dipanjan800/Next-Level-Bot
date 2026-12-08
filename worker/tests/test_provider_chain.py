"""Unit tests for LLMClient ABC and ChainedLLMClient sequential fallback."""

from __future__ import annotations

import pytest

from shared.schemas.aliases import LLMProvider
from worker.advisory.provider import ChainedLLMClient, LLMClient

pytestmark = pytest.mark.unit


class _FakeProvider(LLMClient):
    """Configurable test double for LLMClient providers."""

    def __init__(
        self,
        name: LLMProvider,
        *,
        reply: str = "ok",
        error: Exception | None = None,
        close_error: Exception | None = None,
    ) -> None:
        self._name = name
        self._reply = reply
        self._error = error
        self._close_error = close_error
        self.calls: int = 0
        self.closed: bool = False

    @property
    def provider_name(self) -> LLMProvider:
        return self._name

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        _ = (system_prompt, user_prompt)
        self.calls += 1
        if self._error is not None:
            raise self._error
        return self._reply

    async def aclose(self) -> None:
        self.closed = True
        if self._close_error is not None:
            raise self._close_error


def test_chain_rejects_empty_providers() -> None:
    """ChainedLLMClient rejects an empty provider list immediately."""
    with pytest.raises(ValueError, match="non-empty"):
        ChainedLLMClient([])


async def test_chain_first_provider_succeeds() -> None:
    """When first provider succeeds, subsequent providers are never invoked."""
    primary = _FakeProvider("openrouter", reply="primary reply")
    secondary = _FakeProvider("ollama", reply="secondary reply")
    chain = ChainedLLMClient([primary, secondary])

    assert chain.last_provider_used is None
    result = await chain.complete("sys", "usr")

    assert result == "primary reply"
    assert primary.calls == 1
    assert secondary.calls == 0
    assert chain.last_provider_used == "openrouter"
    assert chain.provider_name == "openrouter"


async def test_chain_falls_back_to_second_and_third() -> None:
    """Falls back across providers sequentially until one succeeds."""
    first = _FakeProvider("openrouter", error=RuntimeError("429"))
    second = _FakeProvider("ollama", reply="local reply")
    chain_two = ChainedLLMClient([first, second])
    assert await chain_two.complete("sys", "usr") == "local reply"
    assert chain_two.last_provider_used == "ollama"

    p1 = _FakeProvider("openrouter", error=RuntimeError("err1"))
    p2 = _FakeProvider("ollama", error=TimeoutError("err2"))
    p3 = _FakeProvider("deterministic_template", reply="third reply")
    chain_three = ChainedLLMClient([p1, p2, p3])
    assert await chain_three.complete("sys", "usr") == "third reply"
    assert p1.calls == 1
    assert p2.calls == 1
    assert p3.calls == 1
    assert chain_three.last_provider_used == "deterministic_template"


async def test_chain_all_fail_raises_runtime_error_with_cause() -> None:
    """Total chain exhaustion raises RuntimeError('all_providers_failed') preserving __cause__."""
    first = _FakeProvider("openrouter", error=RuntimeError("rate limited"))
    root_cause = TimeoutError("ollama down")
    second = _FakeProvider("ollama", error=root_cause)
    chain = ChainedLLMClient([first, second])

    with pytest.raises(RuntimeError, match="all_providers_failed") as exc_info:
        await chain.complete("sys", "usr")

    assert exc_info.value.__cause__ is root_cause
    assert chain.last_provider_used is None


async def test_chain_aclose_closes_all_even_if_one_raises() -> None:
    """aclose() calls close on every provider even if earlier closes raise."""
    p1 = _FakeProvider("openrouter", close_error=RuntimeError("close boom"))
    p2 = _FakeProvider("ollama")
    chain = ChainedLLMClient([p1, p2])

    await chain.aclose()
    assert p1.closed is True
    assert p2.closed is True


async def test_chain_last_provider_used_updates_per_call() -> None:
    """last_provider_used tracks whichever provider served the most recent completion."""
    primary = _FakeProvider("openrouter", error=RuntimeError("429"))
    backup = _FakeProvider("ollama", reply="backup ok")
    chain = ChainedLLMClient([primary, backup])

    await chain.complete("s", "u")
    first_provider = chain.last_provider_used
    assert first_provider == "ollama"

    primary._error = None
    primary._reply = "recovered"
    await chain.complete("s", "u")
    second_provider = chain.last_provider_used
    assert second_provider == "openrouter"
