"""Unit tests for Task 10.3 broker SL/TP verification and position reconciliation."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
import httpx
import pytest

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from worker.execution import (
    SL_TP_VERIFY_KEY,
    DeltaOrderClient,
    reconcile_positions,
    record_sl_tp_verify_api_error,
    record_sl_tp_verify_success,
    verify_sl_tp_present,
)
from worker.execution.position_verifier import _handle_position_mismatch
from worker.risk.kill_switch import InvalidTransitionError
from worker.risk.models import HaltStateSnapshot, ProductInfo

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 12, 9, 4, 0, tzinfo=UTC)
_OLD_FILL = _NOW - timedelta(minutes=5)
_RECENT_FILL = _NOW - timedelta(seconds=20)


def _product(symbol: str = "ETHUSD", product_id: int = 1699) -> ProductInfo:
    return ProductInfo(
        product_id=product_id,
        symbol=symbol,
        contract_value=Decimal("0.01"),
        min_trade_size=1,
        tick_size=Decimal("0.05"),
        max_leverage=Decimal("200"),
    )


def _trade_row(
    *,
    trade_id: int = 1,
    symbol: str = "ETHUSD",
    side: str = "LONG",
    qty: int = 2,
    status: str = "FILLED",
    opened_at: datetime = _OLD_FILL,
    broker_order_id: str = "9001",
    fees: str = "2.5500",
) -> dict[str, Any]:
    return {
        "id": trade_id,
        "symbol": symbol,
        "mode": "intraday",
        "side": side,
        "qty": qty,
        "entry_price": Decimal("3000"),
        "sl_price": Decimal("2940"),
        "tp_price": Decimal("3120"),
        "config_version": "v1",
        "broker_order_id": broker_order_id,
        "fees": Decimal(fees),
        "opened_at": opened_at,
        "status": status,
    }


def _snapshot(state: str = "NORMAL") -> HaltStateSnapshot:
    return HaltStateSnapshot(
        state=state,  # type: ignore[arg-type]
        trading_halted=(state != "NORMAL"),
        halt_reason=ReasonCode.POSITION_MISMATCH if state != "NORMAL" else None,
        halt_triggered_at=_OLD_FILL if state != "NORMAL" else None,
        halt_cleared_at=None,
        halt_cleared_by=None,
        ts_utc=_NOW,
    )


@contextmanager
def _reconcile_ctx(
    trades: list[dict[str, Any]],
    *,
    products: dict[str, ProductInfo] | None = None,
    disabled: set[str] | None = None,
    state: HaltStateSnapshot | None = None,
) -> Iterator[dict[str, Any]]:
    fake_r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    mock_fetch_all = AsyncMock(return_value=trades)
    mock_exec = AsyncMock()
    mock_read_state = AsyncMock(return_value=state or _snapshot("NORMAL"))
    mock_halt = AsyncMock(return_value=True)
    reg = products if products is not None else {"ETHUSD": _product("ETHUSD", 1699)}
    dis = disabled or set()

    with ExitStack() as stack:
        stack.enter_context(patch("worker.execution.position_verifier.fetch_all", mock_fetch_all))
        stack.enter_context(patch("worker.execution.fill_detector.execute", mock_exec))
        stack.enter_context(
            patch("worker.execution.position_verifier.read_current_state", mock_read_state)
        )
        stack.enter_context(
            patch("worker.execution.position_verifier.transition_to_halted_auto", mock_halt)
        )
        stack.enter_context(patch("worker.execution.api_errors.get_redis", return_value=fake_r))
        stack.enter_context(
            patch.dict("worker.execution.position_verifier.PRODUCT_REGISTRY", reg, clear=True)
        )
        stack.enter_context(
            patch(
                "worker.execution.position_verifier.is_symbol_disabled",
                side_effect=lambda s: s in dis,
            )
        )
        try:
            yield {
                "redis": fake_r,
                "execute": mock_exec,
                "halt": mock_halt,
                "read_state": mock_read_state,
            }
        finally:
            pass


async def test_verify_both_present_returns_true() -> None:
    """Returns True when both stop_loss_order and take_profit_order are returned."""

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/orders"
        assert "states=open%2Cpending" in str(request.url)
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {"id": 11, "state": "pending", "stop_order_type": "stop_loss_order"},
                    {"id": 12, "state": "pending", "stop_order_type": "take_profit_order"},
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        assert await verify_sl_tp_present("9001", 1699, client=client) is True


async def test_verify_missing_sl_returns_false() -> None:
    """Returns False immediately when API responds cleanly without SL order."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [{"id": 12, "stop_order_type": "take_profit_order"}],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        assert await verify_sl_tp_present("9001", 1699, client=client) is False


async def test_verify_missing_tp_returns_false() -> None:
    """Returns False immediately when API responds cleanly without TP order."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [{"id": 11, "stop_order_type": "stop_loss_order"}],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        assert await verify_sl_tp_present("9001", 1699, client=client) is False


async def test_verify_api_error_returns_none() -> None:
    """HTTP 500 on /v2/orders returns None (unknown), distinct from False (naked)."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="server_error")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        res = await verify_sl_tp_present("9001", 1699, client=client)

    assert res is None


async def test_verify_client_none_returns_none() -> None:
    """Missing DeltaOrderClient returns None cleanly."""
    with patch("worker.execution.position_verifier.get_default_delta_client", return_value=None):
        assert await verify_sl_tp_present("9001", 1699, client=None) is None


async def test_verify_uses_stop_order_type_field() -> None:
    """Side mismatch on stop_order_type orders prevents false positive verification."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {"id": 11, "side": "sell", "stop_order_type": "stop_loss_order"},
                    {"id": 12, "side": "buy", "stop_order_type": "take_profit_order"},
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        # For LONG, both SL and TP closing legs must be side="sell" -> False
        assert await verify_sl_tp_present("9001", 1699, client=client, side="LONG") is False


async def test_verify_fallback_bracket_field() -> None:
    """Inline bracket_stop_loss_price / bracket_take_profit_price satisfies check too."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {
                        "id": 9001,
                        "bracket_stop_loss_price": "2940",
                        "bracket_take_profit_price": "3120",
                    }
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        assert await verify_sl_tp_present("9001", 1699, client=client) is True


async def test_record_sl_tp_verify_success_and_error_counter() -> None:
    """record_sl_tp_verify_api_error increments and record_sl_tp_verify_success deletes."""
    fake_r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch("worker.execution.api_errors.get_redis", return_value=fake_r):
        assert await record_sl_tp_verify_api_error() == 1
        assert await record_sl_tp_verify_api_error() == 2
        await record_sl_tp_verify_success()
        assert await fake_r.get(SL_TP_VERIFY_KEY) is None
    await fake_r.aclose()


async def test_reconcile_halts_on_confirmed_missing_sl_tp() -> None:
    """Confirmed missing SL/TP (False) halts immediately with POSITION_MISMATCH."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": [{"size": 2}]})
        return httpx.Response(
            200,
            json={"success": True, "result": [{"stop_order_type": "take_profit_order"}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx([_trade_row()]) as mocks:
            changes = await reconcile_positions(client=client, now_utc=_NOW)
            await mocks["redis"].aclose()

    assert changes == 1
    mocks["halt"].assert_awaited_once_with(ReasonCode.POSITION_MISMATCH)


async def test_reconcile_api_error_does_not_halt_immediately() -> None:
    """Single verify None (API error) increments counter to 1 without halting."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": [{"size": 2}]})
        return httpx.Response(503, text="down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx([_trade_row()]) as mocks:
            changes = await reconcile_positions(client=client, now_utc=_NOW)
            counter = await mocks["redis"].get(SL_TP_VERIFY_KEY)
            await mocks["redis"].aclose()

    assert changes == 0
    assert counter == "1"
    mocks["halt"].assert_not_awaited()


async def test_reconcile_api_error_halts_after_3_consecutive() -> None:
    """Three consecutive None verification responses trigger POSITION_MISMATCH halt and reset."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": [{"size": 2}]})
        return httpx.Response(503, text="down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx([_trade_row()]) as mocks:
            assert await reconcile_positions(client=client, now_utc=_NOW) == 0
            assert await reconcile_positions(client=client, now_utc=_NOW) == 0
            mocks["halt"].assert_not_awaited()
            assert await reconcile_positions(client=client, now_utc=_NOW) == 1
            mocks["halt"].assert_awaited_once_with(ReasonCode.POSITION_MISMATCH)
            assert await mocks["redis"].get(SL_TP_VERIFY_KEY) is None
            await mocks["redis"].aclose()


async def test_reconcile_grace_period_skips_recent_fill() -> None:
    """FILLED trade < 60s old skips SL/TP API check cleanly with DEBUG log."""
    orders_called = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal orders_called
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": [{"size": 2}]})
        orders_called = True
        return httpx.Response(200, json={"success": True, "result": []})

    buf = io.StringIO()
    configure_logging(json_format=True, level=logging.DEBUG, stream=buf)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx([_trade_row(opened_at=_RECENT_FILL)]) as mocks:
            changes = await reconcile_positions(client=client, now_utc=_NOW)
            await mocks["redis"].aclose()

    assert changes == 0
    assert orders_called is False
    mocks["halt"].assert_not_awaited()
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines() if line.strip()]
    assert any(e.get("event") == "sl_tp_verify_skipped_recent_fill" for e in logs)


async def test_reconcile_ghost_position_halts() -> None:
    """Broker position with zero DB FILLED/OPEN trades logs ghost_position and halts."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": [{"size": 3}]})
        return httpx.Response(200, json={"success": True, "result": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx([]) as mocks:
            changes = await reconcile_positions(client=client, now_utc=_NOW)
            await mocks["redis"].aclose()

    assert changes == 1
    mocks["halt"].assert_awaited_once_with(ReasonCode.POSITION_MISMATCH)


async def test_reconcile_orphan_closes_via_fills() -> None:
    """Orphan DB FILLED trade with flat broker closes cleanly via /v2/fills."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": []})
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {
                        "id": 1,
                        "order_id": "9001",
                        "size": 2,
                        "price": "3000",
                        "fee": "0.03",
                        "created_at": _OLD_FILL.isoformat(),
                        "meta_data": {"new_position": {"size": 2}},
                    },
                    {
                        "id": 2,
                        "order_id": "9001_tp",
                        "size": 2,
                        "price": "3120",
                        "fee": "0.04",
                        "created_at": (_OLD_FILL + timedelta(minutes=2)).isoformat(),
                        "meta_data": {"new_position": {"size": 0}},
                    },
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx([_trade_row()]) as mocks:
            changes = await reconcile_positions(client=client, now_utc=_NOW)
            await mocks["redis"].aclose()

    assert changes == 1
    mocks["halt"].assert_not_awaited()
    assert "SET status = 'CLOSED'" in mocks["execute"].call_args.args[0]


async def test_reconcile_size_mismatch_halts() -> None:
    """Mismatch between aggregated DB qty and broker position size halts with POSITION_MISMATCH."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": [{"size": -5}]})
        return httpx.Response(200, json={"success": True, "result": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx([_trade_row(qty=2)]) as mocks:
            changes = await reconcile_positions(client=client, now_utc=_NOW)
            await mocks["redis"].aclose()

    assert changes == 1
    mocks["halt"].assert_awaited_once_with(ReasonCode.POSITION_MISMATCH)


async def test_reconcile_no_false_positive_when_match() -> None:
    """Matched size and both SL+TP child orders leave state clean and return 0 changes."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": [{"size": 2}]})
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {"id": 11, "side": "sell", "stop_order_type": "stop_loss_order"},
                    {"id": 12, "side": "sell", "stop_order_type": "take_profit_order"},
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx([_trade_row(qty=2)]) as mocks:
            changes = await reconcile_positions(client=client, now_utc=_NOW)
            await mocks["redis"].aclose()

    assert changes == 0
    mocks["halt"].assert_not_awaited()


async def test_reconcile_aggregates_multiple_filled() -> None:
    """Multiple FILLED rows on the same symbol sum cleanly against broker position size."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": [{"size": 3}]})
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {"id": 11, "side": "sell", "stop_order_type": "stop_loss_order"},
                    {"id": 12, "side": "sell", "stop_order_type": "take_profit_order"},
                ],
            },
        )

    rows = [_trade_row(trade_id=1, qty=1), _trade_row(trade_id=2, qty=2, broker_order_id="9002")]
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx(rows) as mocks:
            changes = await reconcile_positions(client=client, now_utc=_NOW)
            await mocks["redis"].aclose()

    assert changes == 0
    mocks["halt"].assert_not_awaited()


async def test_reconcile_skips_disabled_product() -> None:
    """Disabled products (e.g. PAXGUSD) are skipped cleanly by reconcile_positions."""
    called = False

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"success": True, "result": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with _reconcile_ctx(
            [],
            products={"PAXGUSD": _product("PAXGUSD", 169532)},
            disabled={"PAXGUSD"},
        ) as mocks:
            changes = await reconcile_positions(client=client, now_utc=_NOW)
            await mocks["redis"].aclose()

    assert changes == 0
    assert called is False


async def test_handle_position_mismatch_never_raises() -> None:
    """_handle_position_mismatch catches unexpected DB/transition errors cleanly."""
    with patch(
        "worker.execution.position_verifier.read_current_state",
        AsyncMock(side_effect=RuntimeError("db down")),
    ):
        await _handle_position_mismatch("db_error_case")

    with (
        patch(
            "worker.execution.position_verifier.read_current_state",
            AsyncMock(return_value=_snapshot("NORMAL")),
        ),
        patch(
            "worker.execution.position_verifier.transition_to_halted_auto",
            AsyncMock(side_effect=InvalidTransitionError("race")),
        ),
    ):
        await _handle_position_mismatch("race_case")


async def test_handle_position_mismatch_recovering_logs_only() -> None:
    """During RECOVERING state, mismatch calls log_reconciliation_failed without halting."""
    mock_halt = AsyncMock()
    with (
        patch(
            "worker.execution.position_verifier.read_current_state",
            AsyncMock(return_value=_snapshot("RECOVERING")),
        ),
        patch("worker.execution.position_verifier.transition_to_halted_auto", mock_halt),
        patch("worker.execution.position_verifier.log_reconciliation_failed") as mock_log_rec,
    ):
        await _handle_position_mismatch("recovering_mismatch")

    mock_halt.assert_not_awaited()
    mock_log_rec.assert_called_once_with("recovering_mismatch")
