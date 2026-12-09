"""Unit tests for Task 10.2 Delta REST fill detection and position reconciliation."""

from __future__ import annotations

import io
import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from shared.logging_config import configure_logging
from worker.execution import (
    DeltaOrderClient,
    compute_realized_pnl,
    compute_total_fees,
    poll_closing_fills,
    poll_order_status,
    poll_position,
    reconcile_orders_and_positions,
)
from worker.risk.models import ProductInfo
from worker.scheduler import create_scheduler, register_interval_job

pytestmark = pytest.mark.unit

_OPENED_AT = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


def _product(symbol: str = "ETHUSD", product_id: int = 1699) -> ProductInfo:
    return ProductInfo(
        product_id=product_id,
        symbol=symbol,
        contract_value=Decimal("0.01"),
        min_trade_size=1,
        tick_size=Decimal("0.05"),
        max_leverage=Decimal("200"),
    )


def _open_trade_row(
    *,
    trade_id: int = 1,
    symbol: str = "ETHUSD",
    side: str = "LONG",
    qty: int = 2,
    entry: str = "3000",
    sl: str = "2940",
    tp: str = "3120",
    broker_order_id: str | None = "9001",
    fees: str = "0",
) -> dict[str, Any]:
    return {
        "id": trade_id,
        "client_order_id": f"coid_{trade_id}",
        "symbol": symbol,
        "mode": "intraday",
        "side": side,
        "qty": qty,
        "entry_price": Decimal(entry),
        "sl_price": Decimal(sl),
        "tp_price": Decimal(tp),
        "broker_order_id": broker_order_id,
        "fees": Decimal(fees),
        "opened_at": _OPENED_AT,
    }


async def test_poll_order_status_filled() -> None:
    """GET /v2/orders/{id} returns closed order dict when fully filled."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "id": 9001,
                    "state": "closed",
                    "size": 2,
                    "unfilled_size": 0,
                    "average_fill_price": "2999.5",
                    "paid_commission": "0.03",
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        res = await poll_order_status("9001", client=client)

    assert res is not None
    assert res["state"] == "closed"
    assert res["unfilled_size"] == 0


async def test_poll_order_status_cancelled_zero_fill() -> None:
    """Zero-fill IOC cancel reports state='cancelled' and unfilled_size == size."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {"id": 9002, "state": "cancelled", "size": 2, "unfilled_size": 2},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        res = await poll_order_status("9002", client=client)

    assert res is not None
    assert res["state"] == "cancelled"
    assert int(res["size"]) - int(res["unfilled_size"]) == 0


async def test_poll_order_status_partial_ioc_filled() -> None:
    """Partial IOC fill returns state='cancelled' with 0 < unfilled_size < size."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "id": 9003,
                    "state": "cancelled",
                    "size": 3,
                    "unfilled_size": 1,
                    "average_fill_price": "3000.0",
                    "paid_commission": "0.02",
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        res = await poll_order_status("9003", client=client)

    assert res is not None
    assert res["state"] == "cancelled"
    assert int(res["size"]) - int(res["unfilled_size"]) == 2


async def test_poll_order_status_still_open() -> None:
    """Resting GTC order reports state='open'."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {"id": 9004, "state": "open", "size": 2, "unfilled_size": 2},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        res = await poll_order_status("9004", client=client)

    assert res is not None
    assert res["state"] == "open"


async def test_poll_order_status_http_error_returns_none() -> None:
    """HTTP error on read-only GET fails soft returning None (never raises)."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        res = await poll_order_status("9005", client=client)

    assert res is None


async def test_poll_position_flat_returns_empty_dict() -> None:
    """Empty position list or size=0 resolves to {} (known flat)."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "result": [{"size": 0}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        pos = await poll_position(1699, client=client)

    assert pos == {}


async def test_poll_position_open_returns_size() -> None:
    """Active position returns non-empty dict containing size."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"success": True, "result": [{"product_id": 1699, "size": 2}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        pos = await poll_position(1699, client=client)

    assert pos is not None
    assert pos["size"] == 2


async def test_poll_position_http_error_returns_none() -> None:
    """Position endpoint HTTP error returns None (distinct from {})."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="error")

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        pos = await poll_position(1699, client=client)

    assert pos is None


def test_compute_realized_pnl_long() -> None:
    """LONG GROSS PnL equals (exit - entry) * qty * contract_value * usdt_inr without fees."""
    pnl = compute_realized_pnl(
        Decimal("3000"),
        Decimal("3120"),
        qty=2,
        contract_value=Decimal("0.01"),
        side="LONG",
    )
    # 120 * 2 * 0.01 * 85 = 204.00 INR (GROSS, fees not deducted)
    assert pnl == Decimal("204.00")


def test_compute_realized_pnl_short() -> None:
    """SHORT GROSS PnL uses direction=-1 cleanly."""
    pnl = compute_realized_pnl(
        Decimal("3000"),
        Decimal("2880"),
        qty=2,
        contract_value=Decimal("0.01"),
        side="SHORT",
    )
    assert pnl == Decimal("204.00")


def test_compute_total_fees_inr() -> None:
    """compute_total_fees converts USD entry + closing fees to INR quantized 0.0001."""
    fees = compute_total_fees(Decimal("0.03"), Decimal("0.045"))
    # (0.03 + 0.045) * 85 = 6.3750
    assert fees == Decimal("6.3750")


async def test_closing_fills_filtered_by_new_position_decreasing() -> None:
    """Closing fills are isolated via shrinking |meta_data.new_position.size| for LONG & SHORT."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        # Unordered fills incl. entry (0->-2), partial close (-2->-1), final close (-1->0),
        # plus an unrelated later trade (-1). Stops at 0 so unrelated fill is excluded.
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {
                        "id": 4,
                        "order_id": "9999",
                        "size": 1,
                        "price": "2950",
                        "fee": "0.01",
                        "created_at": (_OPENED_AT + timedelta(seconds=60)).isoformat(),
                        "meta_data": {"new_position": {"size": -1}},
                    },
                    {
                        "id": 2,
                        "order_id": "9010_tp1",
                        "size": 1,
                        "price": "2900",
                        "fee": "0.02",
                        "created_at": (_OPENED_AT + timedelta(seconds=10)).isoformat(),
                        "meta_data": {"new_position": {"size": -1}},
                    },
                    {
                        "id": 1,
                        "order_id": "9010",
                        "size": 2,
                        "price": "3000",
                        "fee": "0.03",
                        "created_at": (_OPENED_AT + timedelta(seconds=1)).isoformat(),
                        "meta_data": {"new_position": {"size": -2}},
                    },
                    {
                        "id": 3,
                        "order_id": "9010_tp2",
                        "size": 1,
                        "price": "2880",
                        "fee": "0.02",
                        "created_at": (_OPENED_AT + timedelta(seconds=20)).isoformat(),
                        "meta_data": {"new_position": {"size": 0}},
                    },
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        closing = await poll_closing_fills(
            1699,
            _OPENED_AT,
            client=client,
            entry_qty=2,
            broker_order_id="9010",
        )

    assert [f["id"] for f in closing] == [2, 3]


async def test_reconcile_open_to_filled_full() -> None:
    """OPEN trade whose entry filled while position remains open transitions to FILLED."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/orders/9001":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": {
                        "id": 9001,
                        "state": "closed",
                        "size": 2,
                        "unfilled_size": 0,
                        "average_fill_price": "3001",
                        "paid_commission": "0.03",
                    },
                },
            )
        return httpx.Response(200, json={"success": True, "result": [{"size": 2}]})

    mock_fetch_all = AsyncMock(return_value=[_open_trade_row()])
    mock_exec = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.fill_detector.fetch_all", mock_fetch_all),
            patch("worker.execution.fill_detector.execute", mock_exec),
            patch(
                "worker.execution.position_verifier.reconcile_positions", AsyncMock(return_value=0)
            ),
            patch.dict(
                "worker.execution.fill_detector.PRODUCT_REGISTRY",
                {"ETHUSD": _product()},
                clear=True,
            ),
        ):
            updated = await reconcile_orders_and_positions(client=client)

    assert updated == 1
    sql, qty, entry_p, fees, tid = mock_exec.call_args.args
    assert "SET status = 'FILLED'" in sql
    assert qty == 2
    assert entry_p == Decimal("3001")
    assert fees == Decimal("2.5500")
    assert tid == 1


async def test_reconcile_open_to_filled_partial_updates_qty() -> None:
    """Partial IOC (state='cancelled', unfilled < size) marks FILLED with actual filled qty."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/orders/9001":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": {
                        "id": 9001,
                        "state": "cancelled",
                        "size": 3,
                        "unfilled_size": 1,
                        "average_fill_price": "3000",
                        "paid_commission": "0.02",
                    },
                },
            )
        return httpx.Response(200, json={"success": True, "result": [{"size": 2}]})

    mock_fetch_all = AsyncMock(return_value=[_open_trade_row(qty=3)])
    mock_exec = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.fill_detector.fetch_all", mock_fetch_all),
            patch("worker.execution.fill_detector.execute", mock_exec),
            patch(
                "worker.execution.position_verifier.reconcile_positions", AsyncMock(return_value=0)
            ),
            patch.dict(
                "worker.execution.fill_detector.PRODUCT_REGISTRY",
                {"ETHUSD": _product()},
                clear=True,
            ),
        ):
            updated = await reconcile_orders_and_positions(client=client)

    assert updated == 1
    sql, qty, *_ = mock_exec.call_args.args
    assert "SET status = 'FILLED'" in sql
    assert qty == 2


async def test_reconcile_open_to_cancelled() -> None:
    """Zero-fill cancelled IOC order transitions OPEN -> CANCELLED."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {"id": 9001, "state": "cancelled", "unfilled_size": 2},
            },
        )

    mock_fetch_all = AsyncMock(return_value=[_open_trade_row(qty=2)])
    mock_exec = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.fill_detector.fetch_all", mock_fetch_all),
            patch("worker.execution.fill_detector.execute", mock_exec),
            patch(
                "worker.execution.position_verifier.reconcile_positions", AsyncMock(return_value=0)
            ),
            patch.dict(
                "worker.execution.fill_detector.PRODUCT_REGISTRY",
                {"ETHUSD": _product()},
                clear=True,
            ),
        ):
            updated = await reconcile_orders_and_positions(client=client)

    assert updated == 1
    assert "SET status = 'CANCELLED'" in mock_exec.call_args.args[0]


async def test_reconcile_fast_fill_close_single_poll() -> None:
    """Fast IOC fill + SL exit within 30s goes OPEN -> CLOSED and logs double fast events."""
    buf = io.StringIO()
    configure_logging(json_format=True, level=logging.INFO, stream=buf)

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/orders/9001":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": {
                        "id": 9001,
                        "state": "closed",
                        "size": 2,
                        "unfilled_size": 0,
                        "average_fill_price": "3000",
                        "paid_commission": "0.03",
                        "updated_at": (_OPENED_AT + timedelta(seconds=1)).isoformat(),
                    },
                },
            )
        if request.url.path == "/v2/positions":
            return httpx.Response(200, json={"success": True, "result": []})
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {
                        "id": 10,
                        "order_id": "9001",
                        "size": 2,
                        "price": "3000",
                        "fee": "0.03",
                        "created_at": (_OPENED_AT + timedelta(seconds=1)).isoformat(),
                        "meta_data": {"new_position": {"size": 2}},
                    },
                    {
                        "id": 11,
                        "order_id": "9001_sl",
                        "size": 2,
                        "price": "2940",
                        "fee": "0.03",
                        "created_at": (_OPENED_AT + timedelta(seconds=6)).isoformat(),
                        "meta_data": {"new_position": {"size": 0}},
                    },
                ],
            },
        )

    mock_fetch_all = AsyncMock(return_value=[_open_trade_row(qty=2)])
    mock_exec = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.fill_detector.fetch_all", mock_fetch_all),
            patch("worker.execution.fill_detector.execute", mock_exec),
            patch(
                "worker.execution.position_verifier.reconcile_positions", AsyncMock(return_value=0)
            ),
            patch.dict(
                "worker.execution.fill_detector.PRODUCT_REGISTRY",
                {"ETHUSD": _product()},
                clear=True,
            ),
        ):
            updated = await reconcile_orders_and_positions(client=client)

    assert updated == 1
    sql, qty, entry_p, gross_pnl, fees, closed_at, tid = mock_exec.call_args.args
    assert "SET status = 'CLOSED'" in sql
    assert qty == 2
    assert entry_p == Decimal("3000")
    # (2940 - 3000) * 2 * 0.01 * 85 = -102.00 GROSS INR
    assert gross_pnl == Decimal("-102.00")
    # (0.03 + 0.03) * 85 = 5.1000 INR
    assert fees == Decimal("5.1000")
    assert closed_at > _OPENED_AT
    assert tid == 1

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines() if line.strip()]
    events = [entry.get("event") for entry in logs]
    assert "trade_filled_fast" in events
    assert "trade_closed_fast" in events
    closed_log = next(e for e in logs if e.get("event") == "trade_closed_fast")
    assert closed_log["outcome"] == "SL"
    assert closed_log["duration_sec"] == 5


async def test_reconcile_filled_to_closed_gross_pnl() -> None:
    """FILLED trade whose position is flat transitions to CLOSED with GROSS realized_pnl."""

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
                        "created_at": _OPENED_AT.isoformat(),
                        "meta_data": {"new_position": {"size": 2}},
                    },
                    {
                        "id": 2,
                        "order_id": "9001_tp",
                        "size": 2,
                        "price": "3120",
                        "fee": "0.04",
                        "created_at": (_OPENED_AT + timedelta(minutes=15)).isoformat(),
                        "meta_data": {"new_position": {"size": 0}},
                    },
                ],
            },
        )

    # Initial fees stored when OPEN->FILLED: 0.03 * 85 = 2.5500 INR
    filled_row = {**_open_trade_row(qty=2, entry="3000", fees="2.5500"), "status": "FILLED"}
    mock_exec = AsyncMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
        client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s", http_client=http)
        with (
            patch("worker.execution.fill_detector.fetch_all", AsyncMock(return_value=[])),
            patch(
                "worker.execution.position_verifier.fetch_all", AsyncMock(return_value=[filled_row])
            ),
            patch("worker.execution.fill_detector.execute", mock_exec),
            patch.dict(
                "worker.execution.position_verifier.PRODUCT_REGISTRY",
                {"ETHUSD": _product()},
                clear=True,
            ),
        ):
            updated = await reconcile_orders_and_positions(client=client)

    assert updated == 1
    sql, gross_pnl, total_fees, closed_at, tid = mock_exec.call_args.args
    assert "SET status = 'CLOSED'" in sql
    # 120 * 2 * 0.01 * 85 = 204.00 GROSS (NOT minus fees!)
    assert gross_pnl == Decimal("204.00")
    # 2.5500 + (0.04 * 85) = 5.9500
    assert total_fees == Decimal("5.9500")
    assert closed_at > _OPENED_AT
    assert tid == 1


async def test_reconcile_skips_missing_product() -> None:
    """Missing symbol in PRODUCT_REGISTRY logs WARNING and skips trade cleanly."""
    buf = io.StringIO()
    configure_logging(json_format=True, level=logging.WARNING, stream=buf)
    mock_fetch_all = AsyncMock(return_value=[_open_trade_row(symbol="UNKNOWNUSD")])
    mock_exec = AsyncMock()

    client = DeltaOrderClient("https://cdn-ind.testnet.deltaex.org", "k", "s")
    try:
        with (
            patch("worker.execution.fill_detector.fetch_all", mock_fetch_all),
            patch("worker.execution.fill_detector.execute", mock_exec),
            patch(
                "worker.execution.position_verifier.reconcile_positions", AsyncMock(return_value=0)
            ),
            patch.dict("worker.execution.fill_detector.PRODUCT_REGISTRY", {}, clear=True),
        ):
            updated = await reconcile_orders_and_positions(client=client)
    finally:
        await client.close()

    assert updated == 0
    mock_exec.assert_not_awaited()
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines() if line.strip()]
    assert any(
        e.get("event") == "reconcile_product_missing" and e.get("level") == "warning" for e in logs
    )


def test_scheduler_registers_reconcile_30s() -> None:
    """register_interval_job registers reconcile_orders at a 30s interval cleanly."""
    scheduler = create_scheduler()
    register_interval_job(
        scheduler,
        "reconcile_orders",
        30,
        lambda: reconcile_orders_and_positions(),
    )
    job = scheduler.get_job("reconcile_orders")
    assert job is not None
    assert int(job.trigger.interval.total_seconds()) == 30
