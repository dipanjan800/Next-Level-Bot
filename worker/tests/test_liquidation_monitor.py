"""Unit tests for Task 10.4 liquidation proximity monitoring and emergency close."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from shared.constants.reason_codes import ReasonCode
from worker.execution import (
    LIQUIDATION_MONITOR_INTERVAL_SECONDS,
    DeltaOrderClient,
    check_liquidation_proximity,
    compute_emergency_close_id,
    compute_liquidation_distance,
    emergency_close_position,
    monitor_liquidations,
)
from worker.risk.models import ProductInfo
from worker.scheduler import create_scheduler, register_interval_job

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)


def _product(symbol: str = "ETHUSD", product_id: int = 1699) -> ProductInfo:
    return ProductInfo(
        product_id=product_id,
        symbol=symbol,
        contract_value=Decimal("0.01"),
        min_trade_size=1,
        tick_size=Decimal("0.05"),
        max_leverage=Decimal("200"),
    )


def _filled_trade(
    *,
    symbol: str = "ETHUSD",
    side: str = "LONG",
    qty: int = 2,
) -> dict[str, Any]:
    return {
        "id": 1,
        "symbol": symbol,
        "mode": "intraday",
        "side": side,
        "qty": qty,
        "entry_price": Decimal("3000"),
        "broker_order_id": "9001",
        "opened_at": _NOW,
    }


def test_distance_long_safe() -> None:
    """LONG distance >= 5% classifies as SAFE."""
    dist, level = check_liquidation_proximity(Decimal("3000"), Decimal("2400"), "LONG")
    assert dist == Decimal("0.2")
    assert level == "SAFE"


def test_distance_long_warn() -> None:
    """LONG 2% <= distance < 5% classifies as WARN."""
    dist, level = check_liquidation_proximity(Decimal("3000"), Decimal("2880"), "LONG")
    assert dist == Decimal("0.04")
    assert level == "WARN"


def test_distance_long_danger() -> None:
    """LONG distance < 2% classifies as DANGER."""
    dist, level = check_liquidation_proximity(Decimal("3000"), Decimal("2955"), "LONG")
    assert dist == Decimal("0.015")
    assert level == "DANGER"


def test_distance_short_safe() -> None:
    """SHORT distance >= 5% classifies as SAFE."""
    dist, level = check_liquidation_proximity(Decimal("3000"), Decimal("3600"), "SHORT")
    assert dist == Decimal("0.2")
    assert level == "SAFE"


def test_distance_short_warn() -> None:
    """SHORT 2% <= distance < 5% classifies as WARN."""
    dist, level = check_liquidation_proximity(Decimal("3000"), Decimal("3090"), "SHORT")
    assert dist == Decimal("0.03")
    assert level == "WARN"


def test_distance_short_danger() -> None:
    """SHORT distance < 2% classifies as DANGER."""
    dist, level = check_liquidation_proximity(Decimal("3000"), Decimal("3045"), "SHORT")
    assert dist == Decimal("0.015")
    assert level == "DANGER"


def test_distance_negative_past_liquidation_is_danger() -> None:
    """Mark price past liquidation_price yields <= 0 distance and DANGER."""
    dist_l = compute_liquidation_distance(Decimal("2390"), Decimal("2400"), "LONG")
    assert dist_l < 0
    _, lvl_l = check_liquidation_proximity(Decimal("2390"), Decimal("2400"), "LONG")
    assert lvl_l == "DANGER"

    _, lvl_s = check_liquidation_proximity(Decimal("3610"), Decimal("3600"), "SHORT")
    assert lvl_s == "DANGER"


async def test_close_posts_market_before_cancel() -> None:
    """Emergency close MUST POST market_order BEFORE calling DELETE /v2/orders/all."""
    calls: list[tuple[str, str]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "POST":
            return httpx.Response(
                200, json={"success": True, "result": {"id": 7701, "state": "closed"}}
            )
        return httpx.Response(200, json={"success": True, "result": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.liquidation_monitor.execute", AsyncMock()),
            patch(
                "worker.execution.liquidation_monitor._handle_position_mismatch",
                AsyncMock(),
            ),
        ):
            ok = await emergency_close_position(_filled_trade(), _product(), client, broker_size=2)

    assert ok is True
    assert calls == [("POST", "/v2/orders"), ("DELETE", "/v2/orders/all")]


async def test_close_uses_reduce_only() -> None:
    """Emergency close payload sends market_order with reduce_only=True and no bracket fields."""
    captured: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            captured.append(json.loads(request.content.decode()))
            return httpx.Response(200, json={"success": True, "result": {"id": 7702}})
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.liquidation_monitor.execute", AsyncMock()),
            patch(
                "worker.execution.liquidation_monitor._handle_position_mismatch",
                AsyncMock(),
            ),
        ):
            await emergency_close_position(_filled_trade(), _product(), client, broker_size=2)

    assert len(captured) == 1
    body = captured[0]
    assert body["order_type"] == "market_order"
    assert body["reduce_only"] is True
    assert body["side"] == "sell"
    assert "bracket_stop_loss_price" not in body
    assert "bracket_take_profit_price" not in body


async def test_close_uses_broker_size() -> None:
    """Authoritative broker_size (not stale trade.qty) determines close order qty."""
    captured: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            captured.append(json.loads(request.content.decode()))
            return httpx.Response(200, json={"success": True, "result": {"id": 7703}})
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.liquidation_monitor.execute", AsyncMock()),
            patch(
                "worker.execution.liquidation_monitor._handle_position_mismatch",
                AsyncMock(),
            ),
        ):
            ok = await emergency_close_position(
                _filled_trade(qty=2), _product(), client, broker_size=5
            )
            noop = await emergency_close_position(
                _filled_trade(qty=2), _product(), client, broker_size=0
            )

    assert ok is True
    assert noop is True
    assert len(captured) == 1
    assert captured[0]["size"] == 5


async def test_close_success_logs_critical_and_halts() -> None:
    """Successful emergency close halts with LIQUIDATION_PROXIMITY_WARN."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"success": True, "result": {"id": 7704}})
        return httpx.Response(200, json={"success": True})

    mock_halt = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.liquidation_monitor.execute", AsyncMock()),
            patch("worker.execution.liquidation_monitor._handle_position_mismatch", mock_halt),
        ):
            ok = await emergency_close_position(_filled_trade(), _product(), client, broker_size=2)

    assert ok is True
    mock_halt.assert_awaited_once_with(
        "liquidation_emergency_close:ETHUSD",
        reason=ReasonCode.LIQUIDATION_PROXIMITY_WARN,
    )


async def test_close_failure_halts_position_mismatch() -> None:
    """HTTP 500 on emergency close fails closed with zero retries and halts POSITION_MISMATCH."""
    post_attempts = 0

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal post_attempts
        post_attempts += 1
        return httpx.Response(500, text="exchange_down")

    mock_halt = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.liquidation_monitor.execute", AsyncMock()),
            patch("worker.execution.liquidation_monitor._handle_position_mismatch", mock_halt),
        ):
            ok = await emergency_close_position(_filled_trade(), _product(), client, broker_size=2)

    assert ok is False
    assert post_attempts == 1
    mock_halt.assert_awaited_once_with(
        "liquidation_close_failed:ETHUSD",
        reason=ReasonCode.POSITION_MISMATCH,
    )


async def test_close_failure_does_not_cancel_sl_tp() -> None:
    """Failed emergency close NEVER calls DELETE /v2/orders/all so resting SL remains intact."""
    delete_called = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal delete_called
        if request.method == "DELETE":
            delete_called = True
        return httpx.Response(502, text="bad_gateway")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.liquidation_monitor.execute", AsyncMock()),
            patch(
                "worker.execution.liquidation_monitor._handle_position_mismatch",
                AsyncMock(),
            ),
        ):
            ok = await emergency_close_position(_filled_trade(), _product(), client, broker_size=2)

    assert ok is False
    assert delete_called is False


def test_close_unique_client_order_id() -> None:
    """compute_emergency_close_id produces unique 32-char SHA-256 prefixes per timestamp."""
    c1 = compute_emergency_close_id("ETHUSD", "2026-12-09T04:30:00+00:00")
    c2 = compute_emergency_close_id("ETHUSD", "2026-12-09T04:30:10+00:00")
    assert len(c1) == 32
    assert len(c2) == 32
    assert c1 != c2


async def test_monitor_skips_when_no_filled_trades() -> None:
    """When DB has zero FILLED trades, monitor_liquidations makes zero API calls."""
    http_called = False

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with patch("worker.execution.liquidation_monitor.fetch_all", AsyncMock(return_value=[])):
            events = await monitor_liquidations(client=client)

    assert events == 0
    assert http_called is False


async def test_monitor_warn_only_no_close() -> None:
    """Distance at 4% logs WARN and writes memory_events without closing or halting."""
    post_called = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_called
        if request.method == "POST":
            post_called = True
        if request.url.path == "/v2/positions/margined":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": [{"product_id": 1699, "size": 2, "liquidation_price": "2880"}],
                },
            )
        return httpx.Response(200, json={"success": True, "result": {"mark_price": "3000"}})

    mock_exec = AsyncMock()
    mock_halt = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch(
                "worker.execution.liquidation_monitor.fetch_all",
                AsyncMock(return_value=[_filled_trade()]),
            ),
            patch("worker.execution.liquidation_monitor.execute", mock_exec),
            patch("worker.execution.liquidation_monitor._handle_position_mismatch", mock_halt),
            patch.dict(
                "worker.execution.liquidation_monitor.PRODUCT_REGISTRY",
                {"ETHUSD": _product()},
                clear=True,
            ),
        ):
            events = await monitor_liquidations(client=client)

    assert events == 1
    assert post_called is False
    mock_halt.assert_not_awaited()
    sql, event_type, severity, code, payload_json, _ts = mock_exec.call_args.args
    assert "INSERT INTO memory_events" in sql
    assert event_type == "liquidation_warn"
    assert severity == "WARN"
    assert code == ReasonCode.LIQUIDATION_PROXIMITY_WARN.value
    assert json.loads(payload_json)["distance_pct"] == "0.04"


async def test_monitor_danger_triggers_close() -> None:
    """Distance < 2% executes reduce-only close, deletes children, writes memory_events, halts."""
    calls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method}:{request.url.path}")
        if request.url.path == "/v2/positions/margined":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": [{"product_id": 1699, "size": -4, "liquidation_price": "3045"}],
                },
            )
        if request.url.path == "/v2/tickers/ETHUSD":
            return httpx.Response(200, json={"success": True, "result": {"mark_price": "3000"}})
        if request.method == "POST":
            return httpx.Response(200, json={"success": True, "result": {"id": 8801}})
        return httpx.Response(200, json={"success": True})

    mock_exec = AsyncMock()
    mock_halt = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch(
                "worker.execution.liquidation_monitor.fetch_all",
                AsyncMock(return_value=[_filled_trade(side="SHORT", qty=2)]),
            ),
            patch("worker.execution.liquidation_monitor.execute", mock_exec),
            patch("worker.execution.liquidation_monitor._handle_position_mismatch", mock_halt),
            patch.dict(
                "worker.execution.liquidation_monitor.PRODUCT_REGISTRY",
                {"ETHUSD": _product()},
                clear=True,
            ),
        ):
            events = await monitor_liquidations(client=client)

    assert events == 1
    assert calls == [
        "GET:/v2/positions/margined",
        "GET:/v2/tickers/ETHUSD",
        "POST:/v2/orders",
        "DELETE:/v2/orders/all",
    ]
    sql, event_type, severity, code, payload_json, _ts = mock_exec.call_args.args
    assert "INSERT INTO memory_events" in sql
    assert event_type == "liquidation_emergency_close"
    assert severity == "ERROR"
    assert code == ReasonCode.LIQUIDATION_PROXIMITY_WARN.value
    payload = json.loads(payload_json)
    assert payload["broker_size"] == 4
    assert payload["close_success"] is True


async def test_monitor_ignores_positions_without_liquidation_price() -> None:
    """Missing or zero liquidation_price skips ticker lookup and triggers no event."""
    ticker_called = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal ticker_called
        if request.url.path.startswith("/v2/tickers"):
            ticker_called = True
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [{"product_id": 1699, "size": 2, "liquidation_price": None}],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch(
                "worker.execution.liquidation_monitor.fetch_all",
                AsyncMock(return_value=[_filled_trade()]),
            ),
            patch.dict(
                "worker.execution.liquidation_monitor.PRODUCT_REGISTRY",
                {"ETHUSD": _product()},
                clear=True,
            ),
        ):
            events = await monitor_liquidations(client=client)

    assert events == 0
    assert ticker_called is False


async def test_monitor_skips_disabled_product() -> None:
    """Disabled products (e.g. PAXGUSD) are skipped without API calls."""
    http_called = False

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200, json={"success": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch(
                "worker.execution.liquidation_monitor.fetch_all",
                AsyncMock(return_value=[_filled_trade(symbol="PAXGUSD")]),
            ),
            patch.dict(
                "worker.execution.liquidation_monitor.PRODUCT_REGISTRY",
                {"PAXGUSD": _product("PAXGUSD", 169532)},
                clear=True,
            ),
            patch("worker.execution.liquidation_monitor.is_symbol_disabled", return_value=True),
        ):
            events = await monitor_liquidations(client=client)

    assert events == 0
    assert http_called is False


def test_scheduler_registers_liquidation_monitor_10s() -> None:
    """register_interval_job registers monitor_liquidations at a 10s interval."""
    scheduler = create_scheduler()
    register_interval_job(
        scheduler,
        "monitor_liquidations",
        LIQUIDATION_MONITOR_INTERVAL_SECONDS,
        lambda: monitor_liquidations(),
    )
    job = scheduler.get_job("monitor_liquidations")
    assert job is not None
    assert int(job.trigger.interval.total_seconds()) == 10
