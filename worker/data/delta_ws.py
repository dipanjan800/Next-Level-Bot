"""Async Delta Exchange India WebSocket client for OHLCV candlestick feeds.

Connects to testnet or live WebSocket endpoints based on DELTA_ENV, subscribes
to 1m/15m/1h candlestick channels, parses compact/verbose JSON messages into
immutable Candle objects, reconnects with 1s..60s exponential backoff, and emits
ReasonCode.KILL_WS_DISCONNECT when an outage exceeds 30 seconds.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime

import websockets
from pydantic import ValidationError
from websockets.exceptions import ConnectionClosed

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from shared.schemas.candle import Candle

__all__ = [
    "BACKOFF_MULTIPLIER",
    "DEFAULT_SYMBOLS",
    "DEFAULT_TIMEFRAMES",
    "DELTA_ENV_VAR",
    "DELTA_WS_DEMO_URL",
    "DELTA_WS_LIVE_URL",
    "INITIAL_BACKOFF_SEC",
    "MAX_BACKOFF_SEC",
    "WS_DISCONNECT_KILL_THRESHOLD_SEC",
    "WS_OPEN_TIMEOUT_SEC",
    "WS_PING_INTERVAL_SEC",
    "WS_PING_TIMEOUT_SEC",
    "DeltaWebSocketClient",
    "resolve_ws_url",
]

DELTA_ENV_VAR = "DELTA_ENV"
DELTA_WS_DEMO_URL = "wss://socket-ind.testnet.deltaex.org"
DELTA_WS_LIVE_URL = "wss://socket.india.delta.exchange"

DEFAULT_SYMBOLS: tuple[str, ...] = ("BTCUSD", "ETHUSD", "PAXGUSD")
DEFAULT_TIMEFRAMES: tuple[str, ...] = ("1m", "15m", "1h")

INITIAL_BACKOFF_SEC = 1.0
MAX_BACKOFF_SEC = 60.0
BACKOFF_MULTIPLIER = 2.0

WS_PING_INTERVAL_SEC = 20.0
WS_PING_TIMEOUT_SEC = 10.0
WS_OPEN_TIMEOUT_SEC = 10.0
WS_DISCONNECT_KILL_THRESHOLD_SEC = 30.0

_EPOCH_SECONDS_MAX_DIGITS = 10
_MICROSECONDS_PER_SECOND = 1_000_000.0
_CANDLE_CHANNEL_PREFIX = "candlestick_"
_IGNORED_FRAME_TYPES: frozenset[str] = frozenset({"pong", "ping", "heartbeat", "subscriptions"})

logger = get_logger(__name__)


def resolve_ws_url(delta_env: str | None = None) -> str:
    """Resolve Delta India WebSocket URL from explicit arg or DELTA_ENV."""
    env_value = (
        delta_env if delta_env is not None else os.environ.get(DELTA_ENV_VAR, "demo")
    ).strip()
    if env_value.lower() == "live":
        return DELTA_WS_LIVE_URL
    return DELTA_WS_DEMO_URL


def _parse_timestamp_utc(raw_ts: object) -> datetime:
    """Convert Unix seconds or microseconds into a UTC-aware datetime."""
    if isinstance(raw_ts, bool) or not isinstance(raw_ts, int | float | str):
        raise ValueError("candle timestamp must be numeric")
    ts_value = float(raw_ts)
    digits = len(str(abs(int(ts_value))))
    if digits > _EPOCH_SECONDS_MAX_DIGITS:
        ts_value /= _MICROSECONDS_PER_SECOND
    return datetime.fromtimestamp(ts_value, tz=UTC)


def _extract_field(payload: dict[str, object], compact_key: str, verbose_key: str) -> object:
    """Extract a field supporting both compact and verbose Delta WS schemas."""
    if compact_key in payload:
        return payload[compact_key]
    if verbose_key in payload:
        return payload[verbose_key]
    raise KeyError(f"missing {compact_key}/{verbose_key}")


class DeltaWebSocketClient:
    """Resilient async WebSocket subscriber for Delta Exchange India candles."""

    def __init__(
        self,
        url: str | None = None,
        symbols: Sequence[str] = DEFAULT_SYMBOLS,
        timeframes: Sequence[str] = DEFAULT_TIMEFRAMES,
        on_candle: Callable[[Candle], Awaitable[None]] | None = None,
    ) -> None:
        """Initialize client target URL, channel subscriptions, and candle hook."""
        self.url = url if url is not None else resolve_ws_url()
        self.symbols: tuple[str, ...] = tuple(symbols)
        self.timeframes: tuple[str, ...] = tuple(timeframes)
        self.on_candle = on_candle
        self._stopped = False

    def build_subscribe_payload(self) -> dict[str, object]:
        """Build Delta v2 WebSocket candlestick channel subscription payload."""
        channels = [
            {"name": f"{_CANDLE_CHANNEL_PREFIX}{tf}", "symbols": list(self.symbols)}
            for tf in self.timeframes
        ]
        return {"type": "subscribe", "payload": {"channels": channels}}

    def _parse_message(self, msg: str) -> Candle | None:
        """Parse raw WS JSON frame into Candle or return None for control frames."""
        if not msg or not msg.strip():
            return None

        data = json.loads(msg)
        if not isinstance(data, dict):
            return None

        msg_type = str(data.get("type", ""))
        if msg_type in _IGNORED_FRAME_TYPES or not msg_type.startswith(_CANDLE_CHANNEL_PREFIX):
            return None

        symbol = str(_extract_field(data, "sy", "symbol"))
        if "res" in data or "resolution" in data:
            timeframe = str(_extract_field(data, "res", "resolution"))
        else:
            timeframe = msg_type.removeprefix(_CANDLE_CHANNEL_PREFIX)

        ts_utc = _parse_timestamp_utc(_extract_field(data, "cst", "candle_start_time"))
        open_px = _extract_field(data, "o", "open")
        high_px = _extract_field(data, "h", "high")
        low_px = _extract_field(data, "l", "low")
        close_px = _extract_field(data, "c", "close")
        volume = _extract_field(data, "v", "volume")

        return Candle.model_validate(
            {
                "symbol": symbol,
                "timeframe": timeframe,
                "ts_utc": ts_utc,
                "open": open_px,
                "high": high_px,
                "low": low_px,
                "close": close_px,
                "volume": volume,
            }
        )

    async def connect_once(self) -> None:
        """Open a single WS session, subscribe, and process frames until closed."""
        logger.info("ws_connecting", url=self.url)
        async with websockets.connect(
            self.url,
            open_timeout=WS_OPEN_TIMEOUT_SEC,
            ping_interval=WS_PING_INTERVAL_SEC,
            ping_timeout=WS_PING_TIMEOUT_SEC,
        ) as ws:
            await ws.send(json.dumps(self.build_subscribe_payload()))
            logger.info(
                "ws_connected",
                url=self.url,
                symbols=list(self.symbols),
                timeframes=list(self.timeframes),
            )

            async for raw_msg in ws:
                if self._stopped:
                    break
                text = raw_msg.decode("utf-8") if isinstance(raw_msg, bytes) else raw_msg
                try:
                    candle = self._parse_message(text)
                except (
                    json.JSONDecodeError,
                    KeyError,
                    TypeError,
                    ValueError,
                    ValidationError,
                ) as exc:
                    logger.error("ws_parse_error", error_type=type(exc).__name__)
                    continue

                if candle is not None and self.on_candle is not None:
                    await self.on_candle(candle)

    async def run(self) -> None:
        """Maintain WS stream with exponential backoff and >30s outage detection."""
        self._stopped = False
        backoff_sec = INITIAL_BACKOFF_SEC
        disconnected_since: float | None = None
        kill_logged = False

        try:
            while not self._stopped:
                try:
                    await self.connect_once()
                    if self._stopped:
                        break
                    disconnected_since = time.monotonic()
                    kill_logged = False
                    backoff_sec = INITIAL_BACKOFF_SEC
                except asyncio.CancelledError:
                    raise
                except (ConnectionClosed, OSError, TimeoutError) as exc:
                    now = time.monotonic()
                    if disconnected_since is None:
                        disconnected_since = now
                    elapsed = now - disconnected_since

                    logger.warning(
                        "ws_disconnected",
                        error_type=type(exc).__name__,
                        backoff_sec=backoff_sec,
                        disconnected_sec=round(elapsed, 2),
                    )
                    if elapsed > WS_DISCONNECT_KILL_THRESHOLD_SEC and not kill_logged:
                        kill_logged = True
                        logger.error(
                            "ws_disconnect_threshold_exceeded",
                            reason_code=ReasonCode.KILL_WS_DISCONNECT,
                            disconnected_sec=round(elapsed, 2),
                        )

                if self._stopped:
                    break

                await asyncio.sleep(backoff_sec)
                backoff_sec = min(backoff_sec * BACKOFF_MULTIPLIER, MAX_BACKOFF_SEC)
        except asyncio.CancelledError:
            logger.info("ws_client_cancelled")
            return

    async def stop(self) -> None:
        """Signal the reconnect loop to exit cleanly."""
        self._stopped = True
        logger.info("ws_client_stop_requested")
