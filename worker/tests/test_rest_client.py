"""Mocked unit tests for worker.data.rest_client and WS reconnect backfill."""

from __future__ import annotations

import io
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import TracebackType
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.candle import Candle
from worker.data.delta_ws import DeltaWebSocketClient
from worker.data.rest_client import DeltaRestClient


class _FakeWebSocket:
    """Minimal async WS session for verifying candle timestamp tracking."""

    def __init__(self, messages: list[str]) -> None:
        self._messages = messages
        self.sent: list[str] = []

    async def __aenter__(self) -> _FakeWebSocket:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    async def send(self, data: str) -> None:
        self.sent.append(data)

    def __aiter__(self) -> AsyncIterator[str]:
        return self._iter_messages()

    async def _iter_messages(self) -> AsyncIterator[str]:
        for msg in self._messages:
            yield msg


async def test_fetch_candles_parses_response() -> None:
    """Reverse-chronological Delta REST payload is parsed and sorted oldest-first."""
    captured_urls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {
                        "time": 1712746140,
                        "open": 68800.0,
                        "high": 68820.0,
                        "low": 68790.0,
                        "close": 68810.0,
                        "volume": 210.0,
                    },
                    {
                        "time": 1712746080,
                        "open": 68792.5,
                        "high": 68805.0,
                        "low": 68777.0,
                        "close": 68800.0,
                        "volume": 163.0,
                    },
                ],
            },
        )

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        rest = DeltaRestClient(base_url="https://cdn-ind.testnet.deltaex.org", client=http_client)
        candles = await rest.fetch_candles("BTCUSD", "1m", 1712746080, 1712746200)

    assert len(candles) == 2
    assert candles[0].ts_utc == datetime.fromtimestamp(1712746080, tz=UTC)
    assert candles[1].ts_utc == datetime.fromtimestamp(1712746140, tz=UTC)
    assert candles[0].ts_utc < candles[1].ts_utc
    assert "/v2/history/candles" in captured_urls[0]
    assert "symbol=BTCUSD" in captured_urls[0]
    assert "resolution=1m" in captured_urls[0]


async def test_fetch_candles_handles_429_retry() -> None:
    """HTTP 429 triggers backoff sleep and succeeds when subsequent retry returns 200."""
    attempts = 0

    def _handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"success": False})
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [
                    {
                        "time": 1712746080,
                        "open": 3200.0,
                        "high": 3210.0,
                        "low": 3195.0,
                        "close": 3205.0,
                        "volume": 50.0,
                    }
                ],
            },
        )

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        rest = DeltaRestClient(client=http_client)
        with patch("worker.data.rest_client.asyncio.sleep", new=AsyncMock()) as mock_sleep:
            candles = await rest.fetch_candles("ETHUSD", "15m", 1712745000, 1712746200)

    assert attempts == 2
    mock_sleep.assert_awaited_once_with(1.0)
    assert len(candles) == 1
    assert candles[0].symbol == "ETHUSD"


async def test_backfill_skips_if_gap_too_large() -> None:
    """Gap exceeding 2x timeframe emits DATA_GAP_DETECTED and skips REST fetch."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock()
    mock_rest.close = AsyncMock()

    client = DeltaWebSocketClient(
        symbols=("BTCUSD",),
        timeframes=("1m",),
        rest_client=mock_rest,
    )
    client.last_ts[("BTCUSD", "1m")] = 1_000_000

    with patch("worker.data.delta_ws.time.time", return_value=1_000_180.0):
        await client._backfill_missed_candles("BTCUSD", "1m")

    mock_rest.fetch_candles.assert_not_awaited()
    assert ("BTCUSD", "1m") in client.gap_detected
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    gap_logs = [entry for entry in logs if entry.get("event") == "data_gap_detected"]
    assert len(gap_logs) == 1
    assert gap_logs[0]["reason_code"] == ReasonCode.DATA_GAP_DETECTED
    assert gap_logs[0]["gap_sec"] == 180


async def test_backfill_fetches_missing_candles() -> None:
    """Gap within 2x timeframe fetches missed candles, calls on_candle, logs completion."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    received: list[Candle] = []

    async def _on_candle(candle: Candle) -> None:
        received.append(candle)

    seen_candle = Candle(
        symbol="ETHUSD",
        timeframe="1m",
        ts_utc=datetime.fromtimestamp(1_000_000, tz=UTC),
        open=3000.0,
        high=3010.0,
        low=2995.0,
        close=3005.0,
        volume=10.0,
    )
    missed_candle = Candle(
        symbol="ETHUSD",
        timeframe="1m",
        ts_utc=datetime.fromtimestamp(1_000_060, tz=UTC),
        open=3005.0,
        high=3020.0,
        low=3002.0,
        close=3015.0,
        volume=15.0,
    )

    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock(return_value=[seen_candle, missed_candle])
    mock_rest.close = AsyncMock()

    client = DeltaWebSocketClient(
        symbols=("ETHUSD",),
        timeframes=("1m",),
        on_candle=_on_candle,
        rest_client=mock_rest,
    )
    client.last_ts[("ETHUSD", "1m")] = 1_000_000
    client.gap_detected.add(("ETHUSD", "1m"))

    with patch("worker.data.delta_ws.time.time", return_value=1_000_090.0):
        await client._backfill_missed_candles("ETHUSD", "1m")

    mock_rest.fetch_candles.assert_awaited_once_with(
        symbol="ETHUSD",
        timeframe="1m",
        start_ts=1_000_000,
        end_ts=1_000_090,
    )
    assert received == [missed_candle]
    assert client.last_ts[("ETHUSD", "1m")] == 1_000_060
    assert ("ETHUSD", "1m") not in client.gap_detected

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    done_logs = [entry for entry in logs if entry.get("event") == "ws_backfill_completed"]
    assert len(done_logs) == 1
    assert done_logs[0]["reason_code"] == ReasonCode.WS_BACKFILL_COMPLETED
    assert done_logs[0]["gap_sec"] == 90


async def test_backfill_does_nothing_if_no_gap() -> None:
    """Initial boot (None last_ts) and non-positive gaps do not invoke REST fetch."""
    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock()
    mock_rest.close = AsyncMock()

    client = DeltaWebSocketClient(
        symbols=("PAXGUSD",),
        timeframes=("1h",),
        rest_client=mock_rest,
    )

    await client._backfill_missed_candles("PAXGUSD", "1h")
    mock_rest.fetch_candles.assert_not_awaited()

    client.last_ts[("PAXGUSD", "1h")] = 1_000_500
    with patch("worker.data.delta_ws.time.time", return_value=1_000_500.0):
        await client._backfill_missed_candles("PAXGUSD", "1h")
    mock_rest.fetch_candles.assert_not_awaited()


async def test_last_ts_updates_on_candle_receive() -> None:
    """Receiving a WS candle updates last_ts[(symbol, timeframe)] in Unix seconds."""
    candle_msg = json.dumps(
        {
            "type": "candlestick_1m",
            "sy": "BTCUSD",
            "o": 68400.0,
            "h": 68450.0,
            "l": 68390.0,
            "c": 68420.0,
            "v": 100.0,
            "cst": 1712745200000000,
        }
    )
    fake_ws = _FakeWebSocket([candle_msg])
    mock_rest = MagicMock(spec=DeltaRestClient)
    mock_rest.fetch_candles = AsyncMock()
    mock_rest.close = AsyncMock()

    client = DeltaWebSocketClient(
        symbols=("BTCUSD",),
        timeframes=("1m",),
        rest_client=mock_rest,
    )

    with patch("worker.data.delta_ws.websockets.connect", return_value=fake_ws):
        await client.connect_once()

    assert client.last_ts[("BTCUSD", "1m")] == 1712745200
    mock_rest.fetch_candles.assert_not_awaited()
