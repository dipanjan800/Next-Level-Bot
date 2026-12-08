"""Unit tests for Task 10.1 Delta bracket execution, leverage sync, and cycle integration."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
import httpx
import pytest

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.redis_client import DeltaRateLimiter
from shared.schemas.advisory import Advisory
from worker.cycle import _stage_execution
from worker.execution import (
    API_ERROR_COUNTER_KEY,
    BracketExecutionError,
    DeltaOrderClient,
    get_consecutive_errors,
    record_order_failure,
    record_order_success,
    set_default_delta_client,
    snap_leverage,
)
from worker.risk.models import HaltStateSnapshot, PositionIntent, ProductInfo

pytestmark = pytest.mark.unit

_CYCLE_TS = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


def _product(symbol: str = "ETHUSD", product_id: int = 1699) -> ProductInfo:
    return ProductInfo(
        product_id=product_id,
        symbol=symbol,
        contract_value=Decimal("0.01"),
        min_trade_size=1,
        tick_size=Decimal("0.05"),
        max_leverage=Decimal("200"),
    )


def _intent(symbol: str = "ETHUSD", side: str = "LONG", qty: int = 2) -> PositionIntent:
    if side == "LONG":
        sl, entry, tp = Decimal("2940"), Decimal("3000"), Decimal("3120")
    else:
        tp, entry, sl = Decimal("2880"), Decimal("3000"), Decimal("3060")
    return PositionIntent(
        symbol=symbol,
        mode="intraday",
        side=side,  # type: ignore[arg-type]
        qty=qty,
        entry_price_usd=entry,
        sl_price_usd=sl,
        tp_price_usd=tp,
        sl_distance_pct=Decimal("0.02"),
        tp_distance_pct=Decimal("0.04"),
        position_notional_inr=Decimal("5100"),
        risk_amount_inr=Decimal("102"),
        leverage=Decimal("2.5"),
        kelly_fraction_used=Decimal("0.25"),
        config_version="v1",
        ts_utc=_CYCLE_TS,
    )


def _advisory(symbol: str = "ETHUSD", decision: str = "NO_TRADE") -> Advisory:
    return Advisory(
        symbol=symbol,
        mode="intraday",
        decision=decision,  # type: ignore[arg-type]
        bull_view="Skipped (intraday risk-only mode).",
        bear_view="Skipped (intraday risk-only mode).",
        risk_note="Watch spread",
        summary="Advisory caution logged",
        provider="deterministic_template",
        prompt_version="p1",
        fallback_used=True,
        config_version="v1",
        ts_utc=_CYCLE_TS,
    )


def _normal_state() -> HaltStateSnapshot:
    return HaltStateSnapshot(
        state="NORMAL",
        trading_halted=False,
        halt_reason=None,
        halt_triggered_at=None,
        halt_cleared_at=None,
        halt_cleared_by=None,
        ts_utc=_CYCLE_TS,
    )


@contextmanager
def _execution_cycle_context(
    client: DeltaOrderClient,
    *,
    state: HaltStateSnapshot | None = None,
    products: dict[str, ProductInfo] | None = None,
    used_coid: bool = False,
) -> Iterator[dict[str, AsyncMock]]:
    set_default_delta_client(client)
    mock_execute = AsyncMock()
    mock_used = AsyncMock(return_value=used_coid)
    mock_ok = AsyncMock()
    mock_fail = AsyncMock(return_value=1)
    mock_read = AsyncMock(return_value=state or _normal_state())
    reg = products if products is not None else {"ETHUSD": _product("ETHUSD", 1699)}

    with ExitStack() as stack:
        stack.enter_context(patch("worker.cycle.read_current_state", mock_read))
        stack.enter_context(patch("worker.cycle.is_client_order_id_used", mock_used))
        stack.enter_context(patch("worker.cycle.execute", mock_execute))
        stack.enter_context(patch("worker.cycle.record_order_success", mock_ok))
        stack.enter_context(patch("worker.cycle.record_order_failure", mock_fail))
        stack.enter_context(patch.dict("worker.cycle.PRODUCT_REGISTRY", reg, clear=True))
        try:
            yield {
                "execute": mock_execute,
                "used": mock_used,
                "ok": mock_ok,
                "fail": mock_fail,
                "read": mock_read,
            }
        finally:
            set_default_delta_client(None)


async def test_set_leverage_called_before_order() -> None:
    """place_bracket_order snaps leverage down to slider step and syncs BEFORE /v2/orders."""
    calls: list[tuple[str, dict[str, Any]]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, json.loads(request.content.decode())))
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True, "result": {"leverage": "2"}})
        return httpx.Response(200, json={"success": True, "result": {"id": 9901, "state": "open"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient(
            base_url="https://cdn-ind.testnet.deltaex.org",
            api_key="k",
            api_secret="s",
            http_client=http,
        )
        res = await client.place_bracket_order(_intent(), _product(), "a" * 32)

    assert len(calls) == 2
    assert calls[0] == ("/v2/products/1699/orders/leverage", {"leverage": "2"})
    assert calls[1][0] == "/v2/orders"
    assert res.broker_order_id == 9901


def test_snap_to_nearest_floor() -> None:
    """snap_leverage floors fractional/non-slider leverage down to prevent over-leverage."""
    btc_live = [1, 10, 25, 50, 100, 150, 200]
    eth_live = [1, 2, 5, 10, 25, 50, 100, 200]
    assert snap_leverage(Decimal("2.5"), btc_live) == 1
    assert snap_leverage(Decimal("12"), btc_live) == 10
    assert snap_leverage(Decimal("2.5"), eth_live) == 2


def test_snap_below_1_returns_min_1() -> None:
    """Leverages below the lowest slider step clamp safely to minimum (1x)."""
    assert snap_leverage(Decimal("0.72"), [1, 10, 25, 50]) == 1
    assert snap_leverage(Decimal("0.4"), [1, 2, 5, 10]) == 1


async def test_snap_exact_match_unchanged() -> None:
    """Exact slider match sends value unchanged and does NOT emit leverage_snapped log."""
    buf = io.StringIO()
    configure_logging(json_format=True, level=logging.INFO, stream=buf)
    sent: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content.decode()))
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        await client.set_leverage(
            1699,
            Decimal("5"),
            slider_values=[1, 2, 5, 10, 25],
            symbol="ETHUSD",
        )

    assert sent == [{"leverage": "5"}]
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines() if line.strip()]
    assert not any(entry.get("event") == "leverage_snapped" for entry in logs)


async def test_set_leverage_uses_snapped_value() -> None:
    """set_leverage snaps down via slider_values and emits INFO leverage_snapped log."""
    buf = io.StringIO()
    configure_logging(json_format=True, level=logging.INFO, stream=buf)
    sent: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content.decode()))
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        await client.set_leverage(
            1699,
            Decimal("2.5"),
            slider_values=[1, 2, 5, 10, 25],
            symbol="ETHUSD",
        )

    assert sent == [{"leverage": "2"}]
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines() if line.strip()]
    snapped_logs = [e for e in logs if e.get("event") == "leverage_snapped"]
    assert len(snapped_logs) == 1
    assert snapped_logs[0]["level"] == "info"
    assert snapped_logs[0]["original"] == "2.5"
    assert snapped_logs[0]["snapped"] == 2
    assert snapped_logs[0]["symbol"] == "ETHUSD"


async def test_set_leverage_without_sliders_logs_warning() -> None:
    """Calling set_leverage without slider_values logs WARNING (does not raise)."""
    buf = io.StringIO()
    configure_logging(json_format=True, level=logging.WARNING, stream=buf)
    sent: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content.decode()))
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        await client.set_leverage(1699, Decimal("2.5"), symbol="ETHUSD")

    assert sent == [{"leverage": "2.5"}]
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines() if line.strip()]
    warn_logs = [e for e in logs if e.get("event") == "set_leverage_called_without_sliders"]
    assert len(warn_logs) == 1
    assert warn_logs[0]["level"] == "warning"


async def test_place_bracket_order_success() -> None:
    """Single POST /v2/orders contains entry, SL, TP, product_id, and client_order_id."""
    captured: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True, "result": {"leverage": "2.5"}})
        captured.append(json.loads(request.content.decode()))
        return httpx.Response(
            200,
            json={"success": True, "result": {"id": 424242, "state": "open"}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient(
            base_url="https://cdn-ind.testnet.deltaex.org",
            api_key="k",
            api_secret="s",
            http_client=http,
        )
        res = await client.place_bracket_order(_intent(), _product(), "coid_123")

    assert len(captured) == 1
    body = captured[0]
    assert body["product_id"] == 1699
    assert body["size"] == 2
    assert body["side"] == "buy"
    assert body["order_type"] == "limit_order"
    assert body["limit_price"] == "3000"
    assert body["bracket_stop_loss_price"] == "2940"
    assert body["bracket_take_profit_price"] == "3120"
    assert body["bracket_stop_trigger_method"] == "mark_price"
    assert body["client_order_id"] == "coid_123"
    assert res.status == "submitted"
    assert res.raw_state == "open"
    assert res.broker_order_id == 424242


async def test_place_bracket_uses_ioc_time_in_force() -> None:
    """Default time_in_force is 'ioc' per Decision 5."""
    captured_tif: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True})
        body = json.loads(request.content.decode())
        captured_tif.append(body["time_in_force"])
        return httpx.Response(200, json={"success": True, "result": {"id": 11, "state": "closed"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient(
            base_url="https://cdn-ind.testnet.deltaex.org",
            api_key="k",
            api_secret="s",
            http_client=http,
        )
        await client.place_bracket_order(_intent(), _product(), "c1")

    assert captured_tif == ["ioc"]


async def test_place_bracket_order_http_500_no_retry() -> None:
    """HTTP 500 on POST /v2/orders triggers zero retries and raises BracketExecutionError."""
    order_attempts = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal order_attempts
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True})
        order_attempts += 1
        return httpx.Response(500, text="internal server error")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient(
            base_url="https://cdn-ind.testnet.deltaex.org",
            api_key="k",
            api_secret="s",
            http_client=http,
        )
        with pytest.raises(BracketExecutionError) as exc_info:
            await client.place_bracket_order(_intent(), _product(), "c_500")

    assert order_attempts == 1
    assert exc_info.value.reason == "http_500"
    assert exc_info.value.http_status == 500


async def test_place_bracket_order_http_429_no_retry() -> None:
    """HTTP 429 on POST /v2/orders NEVER retries and fails closed."""
    order_attempts = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal order_attempts
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True})
        order_attempts += 1
        return httpx.Response(429, text="rate_limited")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient(
            base_url="https://cdn-ind.testnet.deltaex.org",
            api_key="k",
            api_secret="s",
            http_client=http,
        )
        with pytest.raises(BracketExecutionError) as exc_info:
            await client.place_bracket_order(_intent(), _product(), "c_429")

    assert order_attempts == 1
    assert exc_info.value.http_status == 429


async def test_place_bracket_order_delta_error_response() -> None:
    """HTTP 200 with success=false raises BracketExecutionError(reason='api_error')."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True})
        return httpx.Response(
            200,
            json={"success": False, "error": {"code": "insufficient_margin"}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient(
            base_url="https://cdn-ind.testnet.deltaex.org",
            api_key="k",
            api_secret="s",
            http_client=http,
        )
        with pytest.raises(BracketExecutionError) as exc_info:
            await client.place_bracket_order(_intent(), _product(), "c_err")

    assert exc_info.value.reason == "api_error"
    assert "insufficient_margin" in (exc_info.value.delta_error or "")


async def test_place_bracket_order_network_timeout() -> None:
    """TimeoutException raises BracketExecutionError(reason='request_timeout') with no retry."""
    attempts = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True})
        attempts += 1
        raise httpx.ReadTimeout("timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient(
            base_url="https://cdn-ind.testnet.deltaex.org",
            api_key="k",
            api_secret="s",
            http_client=http,
        )
        with pytest.raises(BracketExecutionError) as exc_info:
            await client.place_bracket_order(_intent(), _product(), "c_to")

    assert attempts == 1
    assert exc_info.value.reason == "request_timeout"


async def test_set_leverage_failure_aborts_order() -> None:
    """Leverage error aborts immediately and NEVER posts to /v2/orders."""
    paths: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(400, text="bad_leverage")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient(
            base_url="https://cdn-ind.testnet.deltaex.org",
            api_key="k",
            api_secret="s",
            http_client=http,
        )
        with pytest.raises(BracketExecutionError) as exc_info:
            await client.place_bracket_order(_intent(), _product(), "c_lev_fail")

    assert exc_info.value.reason == "http_400"
    assert paths == ["/v2/products/1699/orders/leverage"]


async def test_place_bracket_rate_limiter_blocked() -> None:
    """DeltaRateLimiter rejection raises BracketExecutionError before HTTP dispatch."""
    http_called = False

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200, json={"success": True})

    fake_r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    limiter = DeltaRateLimiter(fake_r)

    with patch("shared.redis_client.LIMIT_1S_OPS", 1):
        await limiter.acquire(weight=1, scope="product_1699_leverage")  # exhaust 1s slot

        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
            client = DeltaOrderClient(
                base_url="https://cdn-ind.testnet.deltaex.org",
                api_key="k",
                api_secret="s",
                http_client=http,
                rate_limiter=limiter,
            )
            with pytest.raises(BracketExecutionError) as exc_info:
                await client.place_bracket_order(_intent(), _product(), "c_rl")

    assert exc_info.value.reason == "rate_limit_exceeded"
    assert http_called is False
    await fake_r.aclose()


async def test_trade_row_inserted_on_success() -> None:
    """_stage_execution inserts trades row with status='OPEN' and resets error counter."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, json={"success": True, "result": {"id": 777, "state": "open"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _execution_cycle_context(client) as mocks:
            results = await _stage_execution("intraday", [_intent()], cycle_ts=_CYCLE_TS)

    assert len(results) == 1
    assert results[0].broker_order_id == 777
    mocks["execute"].assert_awaited_once()
    sql, *params = mocks["execute"].call_args.args
    assert "INSERT INTO trades" in sql
    assert "'OPEN'" in sql
    assert params[9] == "777"
    mocks["ok"].assert_awaited_once()
    mocks["fail"].assert_not_awaited()


async def test_trade_row_not_inserted_on_failure() -> None:
    """BracketExecutionError prevents trades INSERT and increments API error counter."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True})
        return httpx.Response(502, text="bad gateway")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _execution_cycle_context(client) as mocks:
            results = await _stage_execution("intraday", [_intent()], cycle_ts=_CYCLE_TS)

    assert results == []
    mocks["execute"].assert_not_awaited()
    mocks["fail"].assert_awaited_once()
    mocks["ok"].assert_not_awaited()


async def test_kill_api_errors_counter_at_3_and_reset_on_success() -> None:
    """3 consecutive failures trigger KILL_API_ERRORS halt; success resets counter via DELETE."""
    fake_r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    mock_halt = AsyncMock()

    with (
        patch("worker.execution.api_errors.get_redis", return_value=fake_r),
        patch("worker.execution.api_errors.transition_to_halted_auto", mock_halt),
    ):
        assert await record_order_failure() == 1
        assert await get_consecutive_errors() == 1
        await record_order_success()
        assert await fake_r.get(API_ERROR_COUNTER_KEY) is None

        assert await record_order_failure() == 1
        assert await record_order_failure() == 2
        mock_halt.assert_not_awaited()

        assert await record_order_failure() == 3
        mock_halt.assert_awaited_once_with(ReasonCode.KILL_API_ERRORS)
        # Counter deleted in finally so recovery doesn't immediately re-trip.
        assert await get_consecutive_errors() == 0

    await fake_r.aclose()


async def test_cycle_execution_respects_halted_state() -> None:
    """Non-NORMAL kill-switch state aborts _stage_execution before placing any order."""
    called = False

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"success": True})

    halted = HaltStateSnapshot(
        state="HALTED_MANUAL",
        trading_halted=True,
        halt_reason=ReasonCode.MANUAL_HALT,
        halt_triggered_at=_CYCLE_TS,
        halt_cleared_at=None,
        halt_cleared_by=None,
        ts_utc=_CYCLE_TS,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _execution_cycle_context(client, state=halted) as mocks:
            results = await _stage_execution("intraday", [_intent()], cycle_ts=_CYCLE_TS)

    assert results == []
    assert called is False
    mocks["execute"].assert_not_awaited()


async def test_cycle_execution_partial_batch() -> None:
    """First failing intent is skipped while subsequent valid intent succeeds."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v2/products/1699"):
            return httpx.Response(200, json={"success": True})
        if request.url.path.startswith("/v2/products/169532"):
            return httpx.Response(200, json={"success": True})
        body = json.loads(request.content.decode())
        if body["product_id"] == 1699:
            return httpx.Response(500, text="fail_eth")
        return httpx.Response(200, json={"success": True, "result": {"id": 888, "state": "open"}})

    products = {
        "ETHUSD": _product("ETHUSD", 1699),
        "PAXGUSD": _product("PAXGUSD", 169532),
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _execution_cycle_context(client, products=products) as mocks:
            results = await _stage_execution(
                "intraday",
                [_intent("ETHUSD"), _intent("PAXGUSD")],
                cycle_ts=_CYCLE_TS,
            )

    assert len(results) == 1
    assert results[0].symbol == "PAXGUSD"
    mocks["fail"].assert_awaited_once()
    mocks["ok"].assert_awaited_once()
    mocks["execute"].assert_awaited_once()


async def test_cycle_execution_skips_duplicate_client_order_id() -> None:
    """Existing client_order_id in Postgres skips order submission."""
    http_called = False

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _execution_cycle_context(client, used_coid=True) as mocks:
            results = await _stage_execution("intraday", [_intent()], cycle_ts=_CYCLE_TS)

    assert results == []
    assert http_called is False
    mocks["execute"].assert_not_awaited()


async def test_cycle_execution_logs_advisory_but_does_not_block() -> None:
    """NO_TRADE advisory is logged for auditability but does NOT block order submission."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/orders/leverage"):
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, json={"success": True, "result": {"id": 555, "state": "open"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _execution_cycle_context(client) as mocks:
            results = await _stage_execution(
                "intraday",
                [_intent()],
                cycle_ts=_CYCLE_TS,
                advisories=[_advisory("ETHUSD", decision="NO_TRADE")],
            )

    assert len(results) == 1
    assert results[0].broker_order_id == 555
    mocks["execute"].assert_awaited_once()
