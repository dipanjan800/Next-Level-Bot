"""Unit tests for Task 8.1a Delta /v2/products startup loading and PAXG validation."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from worker.data.rest_client import DeltaRestClient
from worker.risk.startup_products import (
    DISABLED_SYMBOLS,
    PRODUCT_REGISTRY,
    get_paxg_price_estimate_usd,
    init_startup_products,
    is_symbol_disabled,
)


@pytest.fixture(autouse=True)
def _clean_product_state() -> Iterator[None]:
    """Reset PRODUCT_REGISTRY and DISABLED_SYMBOLS around every startup product test."""
    PRODUCT_REGISTRY.clear()
    DISABLED_SYMBOLS.clear()
    try:
        yield
    finally:
        PRODUCT_REGISTRY.clear()
        DISABLED_SYMBOLS.clear()


def _raw_product(
    symbol: str,
    *,
    product_id: int = 1699,
    contract_value: str = "0.001",
    min_trade_size: int | None = 1,
    tick_size: str = "0.5",
    max_leverage: str | None = "50",
) -> dict[str, object]:
    """Build a raw /v2/products payload item."""
    return {
        "id": product_id,
        "symbol": symbol,
        "contract_value": contract_value,
        "min_trade_size": min_trade_size,
        "tick_size": tick_size,
        "max_leverage": max_leverage,
    }


async def test_fetch_products_returns_list() -> None:
    """DeltaRestClient.fetch_products GETs /v2/products and returns raw product dicts."""
    captured_urls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    _raw_product("BTCUSD", contract_value="0.001"),
                    _raw_product("ETHUSD", contract_value="0.01", tick_size="0.1"),
                ],
            },
        )

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        rest = DeltaRestClient(base_url="https://cdn-ind.testnet.deltaex.org", client=client)
        rows = await rest.fetch_products()

    assert len(rows) == 2
    assert rows[0]["symbol"] == "BTCUSD"
    assert "/v2/products" in captured_urls[0]


async def test_init_startup_products_populates_registry() -> None:
    """Tracked symbols populate PRODUCT_REGISTRY and BTC is never disabled at startup."""
    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_products = AsyncMock(
        return_value=[
            _raw_product("BTCUSD", contract_value="0.1", min_trade_size=10),
            _raw_product("ETHUSD", contract_value="0.01", min_trade_size=1),
            _raw_product("PAXGUSD", contract_value="0.001", min_trade_size=1),
            _raw_product("SOLUSD", contract_value="1"),
        ]
    )

    await init_startup_products(mock_rest)

    assert set(PRODUCT_REGISTRY.keys()) == {"BTCUSD", "ETHUSD", "PAXGUSD"}
    assert PRODUCT_REGISTRY["BTCUSD"].contract_value == Decimal("0.1")
    assert PRODUCT_REGISTRY["BTCUSD"].min_trade_size == 10
    # Even oversized BTC is only checked per-cycle, never disabled at startup.
    assert "BTCUSD" not in DISABLED_SYMBOLS
    assert "PAXGUSD" not in DISABLED_SYMBOLS


async def test_init_startup_products_fails_closed_on_http_error() -> None:
    """Failure to fetch /v2/products logs ERROR and raises so worker startup aborts."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_rest = MagicMock(spec=DeltaRestClient)
    req = httpx.Request("GET", "https://cdn-ind.testnet.deltaex.org/v2/products")
    mock_rest.fetch_products = AsyncMock(
        side_effect=httpx.HTTPStatusError(
            "server_error",
            request=req,
            response=httpx.Response(500, request=req),
        )
    )

    with pytest.raises(httpx.HTTPStatusError):
        await init_startup_products(mock_rest)

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(
        entry.get("event") == "startup_products_fetch_failed" and entry.get("level") == "error"
        for entry in logs
    )


async def test_paxg_disabled_if_lot_too_large() -> None:
    """Oversized PAXG minimum lot disables PAXGUSD and logs PAXG_DISABLED_AT_STARTUP."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_rest = MagicMock(spec=DeltaRestClient)
    # 1 * 0.1 * 2500 * 85 * 0.02 = 425 > 200 (10000 * 0.02)
    mock_rest.fetch_products = AsyncMock(
        return_value=[
            _raw_product("BTCUSD", contract_value="0.001"),
            _raw_product("ETHUSD", contract_value="0.01"),
            _raw_product("PAXGUSD", contract_value="0.1", min_trade_size=1),
        ]
    )

    await init_startup_products(mock_rest)

    assert "PAXGUSD" in DISABLED_SYMBOLS
    assert is_symbol_disabled("PAXGUSD") is True
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(
        entry.get("reason_code") == ReasonCode.PAXG_DISABLED_AT_STARTUP.value for entry in logs
    )


async def test_paxg_enabled_if_lot_within_budget() -> None:
    """Affordable PAXG minimum lot leaves PAXGUSD enabled."""
    assert get_paxg_price_estimate_usd() == Decimal("2500")
    mock_rest = MagicMock(spec=DeltaRestClient)
    # 1 * 0.001 * 2500 * 85 * 0.02 = 4.25 <= 200
    mock_rest.fetch_products = AsyncMock(
        return_value=[
            _raw_product("BTCUSD", contract_value="0.001"),
            _raw_product("ETHUSD", contract_value="0.01"),
            _raw_product("PAXGUSD", contract_value="0.001", min_trade_size=1),
        ]
    )

    await init_startup_products(mock_rest)

    assert "PAXGUSD" not in DISABLED_SYMBOLS
    assert is_symbol_disabled("PAXGUSD") is False


def test_is_symbol_disabled() -> None:
    """is_symbol_disabled reflects membership in DISABLED_SYMBOLS."""
    assert is_symbol_disabled("PAXGUSD") is False
    DISABLED_SYMBOLS.add("PAXGUSD")
    assert is_symbol_disabled("PAXGUSD") is True
    assert is_symbol_disabled("ETHUSD") is False


def test_products_registry_cleared_between_tests() -> None:
    """Autouse fixture isolates PRODUCT_REGISTRY and DISABLED_SYMBOLS between tests."""
    assert not PRODUCT_REGISTRY
    assert not DISABLED_SYMBOLS


async def test_missing_symbol_in_products_logs_warning() -> None:
    """Missing PAXGUSD disables PAXGUSD; missing BTC/ETH logs warning without failing."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_products = AsyncMock(
        return_value=[_raw_product("ETHUSD", contract_value="0.01")]
    )

    await init_startup_products(mock_rest)

    assert "PAXGUSD" in DISABLED_SYMBOLS
    assert "BTCUSD" not in DISABLED_SYMBOLS
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(entry.get("event") == "tracked_symbol_missing_in_products" for entry in logs)
    assert any(
        entry.get("reason_code") == ReasonCode.PAXG_DISABLED_AT_STARTUP.value for entry in logs
    )


async def test_startup_products_uses_fallback_for_null_fields() -> None:
    """Null min_trade_size/max_leverage on demo/live uses LIVE_PRODUCT_FALLBACKS and logs WARN."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_products = AsyncMock(
        return_value=[
            _raw_product(
                "BTCUSD",
                product_id=84,
                contract_value="0.001",
                min_trade_size=None,
                max_leverage=None,
            ),
            _raw_product(
                "ETHUSD",
                product_id=1699,
                contract_value="0.01",
                min_trade_size=None,
                max_leverage=None,
            ),
            _raw_product(
                "PAXGUSD",
                product_id=169532,
                contract_value="0.001",
                min_trade_size=None,
                max_leverage=None,
            ),
        ]
    )

    await init_startup_products(mock_rest)

    # Preserves environment-specific product_id from API while filling missing specs.
    assert PRODUCT_REGISTRY["BTCUSD"].product_id == 84
    assert PRODUCT_REGISTRY["BTCUSD"].min_trade_size == 1
    assert PRODUCT_REGISTRY["BTCUSD"].max_leverage == Decimal("200")
    assert PRODUCT_REGISTRY["BTCUSD"].leverage_slider_values == (1, 10, 25, 50, 100, 150, 200)
    assert PRODUCT_REGISTRY["ETHUSD"].product_id == 1699
    assert PRODUCT_REGISTRY["ETHUSD"].max_leverage == Decimal("200")
    assert PRODUCT_REGISTRY["PAXGUSD"].product_id == 169532
    assert PRODUCT_REGISTRY["PAXGUSD"].max_leverage == Decimal("100")
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    warn_events = [entry for entry in logs if entry.get("event") == "using_fallback_product_meta"]
    assert len(warn_events) == 3
    assert all(entry.get("level") == "warning" for entry in warn_events)
