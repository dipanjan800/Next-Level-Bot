"""Mocked unit tests for worker.data.delta_ws and shared.schemas.candle."""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import TracebackType
from unittest.mock import AsyncMock, MagicMock, patch

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import configure_logging
from shared.schemas.candle import Candle
from worker.data.delta_ws import (
    DEFAULT_SYMBOLS,
    DEFAULT_TIMEFRAMES,
    MAX_BACKOFF_SEC,
    DeltaWebSocketClient,
)


class _FakeWebSocket:
    """Async iterator + context manager mocking a websockets client session."""

    def __init__(self, messages: list[str], error_after: Exception | None = None) -> None:
        self._messages = messages
        self._error_after = error_after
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
        if self._error_after is not None:
            raise self._error_after


def test_parse_valid_candle_message() -> None:
    """_parse_message handles compact/verbose Delta keys and microsecond timestamps."""
    client = DeltaWebSocketClient()

    compact_raw = json.dumps(
        {
            "type": "candlestick_1m",
            "sy": "BTCUSD",
            "res": "1m",
            "o": 68400.5,
            "h": 68450.0,
            "l": 68380.0,
            "c": 68425.0,
            "v": 1542.3,
            "cst": 1712745200000000,
        }
    )
    compact_candle = client._parse_message(compact_raw)
    assert isinstance(compact_candle, Candle)
    assert compact_candle.symbol == "BTCUSD"
    assert compact_candle.timeframe == "1m"
    assert compact_candle.open == 68400.5
    assert compact_candle.high == 68450.0
    assert compact_candle.low == 68380.0
    assert compact_candle.close == 68425.0
    assert compact_candle.volume == 1542.3
    assert compact_candle.ts_utc == datetime.fromtimestamp(1712745200, tz=UTC)

    verbose_raw = json.dumps(
        {
            "type": "candlestick_15m",
            "symbol": "ETHUSD",
            "resolution": "15m",
            "open": 3200.0,
            "high": 3220.0,
            "low": 3190.0,
            "close": 3210.0,
            "volume": 500.0,
            "candle_start_time": 1712745200,
        }
    )
    verbose_candle = client._parse_message(verbose_raw)
    assert isinstance(verbose_candle, Candle)
    assert verbose_candle.symbol == "ETHUSD"
    assert verbose_candle.timeframe == "15m"
    assert verbose_candle.ts_utc == datetime.fromtimestamp(1712745200, tz=UTC)


def test_parse_ignores_heartbeat() -> None:
    """Non-candle control frames (pong, heartbeat, subscriptions, lists) return None."""
    client = DeltaWebSocketClient()

    assert client._parse_message("") is None
    assert client._parse_message("[]") is None
    assert client._parse_message(json.dumps({"type": "pong"})) is None
    assert client._parse_message(json.dumps({"type": "heartbeat"})) is None
    assert client._parse_message(json.dumps({"type": "subscriptions", "payload": {}})) is None


def test_subscribe_payload_format() -> None:
    """build_subscribe_payload emits Delta v2 channels for 5m, 15m, and 1h."""
    client = DeltaWebSocketClient()
    payload = client.build_subscribe_payload()

    assert payload == {
        "type": "subscribe",
        "payload": {
            "channels": [
                {"name": f"candlestick_{tf}", "symbols": list(DEFAULT_SYMBOLS)}
                for tf in DEFAULT_TIMEFRAMES
            ]
        },
    }
    assert DEFAULT_TIMEFRAMES == ("5m", "15m", "1h")


async def test_reconnect_backoff_logic() -> None:
    """Reconnect delays double exponentially (1s, 2s, 4s) on repeated connection failures."""
    client = DeltaWebSocketClient()
    recorded_delays: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        recorded_delays.append(delay)
        if len(recorded_delays) >= 3:
            await client.stop()

    with (
        patch("worker.data.delta_ws.websockets.connect", side_effect=OSError("ws_down")),
        patch("worker.data.delta_ws.asyncio.sleep", new=AsyncMock(side_effect=_fake_sleep)),
    ):
        await client.run()

    assert recorded_delays == [1.0, 2.0, 4.0]


async def test_max_reconnect_delay() -> None:
    """Backoff caps at 60s and emits ERROR KILL_WS_DISCONNECT once outage > 30s."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    client = DeltaWebSocketClient()
    recorded_delays: list[float] = []
    clock_ticks = iter([0.0, 0.0, 1.0, 3.0, 7.0, 15.0, 31.0, 63.0, 123.0])

    async def _fake_sleep(delay: float) -> None:
        recorded_delays.append(delay)
        if len(recorded_delays) >= 8:
            await client.stop()

    with (
        patch("worker.data.delta_ws.websockets.connect", side_effect=OSError("ws_down")),
        patch("worker.data.delta_ws.asyncio.sleep", new=AsyncMock(side_effect=_fake_sleep)),
        patch(
            "worker.data.delta_ws.time.monotonic",
            new=MagicMock(side_effect=lambda: next(clock_ticks, 200.0)),
        ),
    ):
        await client.run()

    assert recorded_delays == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, MAX_BACKOFF_SEC, MAX_BACKOFF_SEC]

    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    kill_logs = [
        entry for entry in logs if entry.get("event") == "ws_disconnect_threshold_exceeded"
    ]
    assert len(kill_logs) == 1
    assert kill_logs[0]["level"] == "error"
    assert kill_logs[0]["reason_code"] == ReasonCode.KILL_WS_DISCONNECT


async def test_run_loop_survives_parse_error() -> None:
    """Malformed JSON frame logs ws_parse_error and continues processing valid candles."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    received: list[Candle] = []
    client: DeltaWebSocketClient | None = None

    async def _on_candle(candle: Candle) -> None:
        received.append(candle)
        if client is not None:
            await client.stop()

    valid_msg = json.dumps(
        {
            "type": "candlestick_1m",
            "sy": "PAXGUSD",
            "o": 2650.0,
            "h": 2655.0,
            "l": 2648.0,
            "c": 2652.0,
            "v": 42.0,
            "cst": 1712745200000000,
        }
    )
    fake_ws = _FakeWebSocket(["{not valid json", valid_msg])
    client = DeltaWebSocketClient(on_candle=_on_candle)

    with (
        patch("worker.data.delta_ws.websockets.connect", return_value=fake_ws),
        patch("worker.data.delta_ws.asyncio.sleep", new=AsyncMock()),
    ):
        await asyncio.wait_for(client.run(), timeout=2.0)

    assert len(received) == 1
    assert received[0].symbol == "PAXGUSD"
    logs = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert any(entry.get("event") == "ws_parse_error" for entry in logs)
    assert len(fake_ws.sent) == 1
