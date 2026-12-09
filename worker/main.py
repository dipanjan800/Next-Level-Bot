"""Worker entrypoint running scheduled scalping, intraday, and swing heartbeats."""

from __future__ import annotations

import asyncio
import signal
import uuid
from collections.abc import Awaitable, Callable
from types import FrameType

import structlog
from dotenv import load_dotenv

from shared.logging_config import configure_logging, get_logger
from shared.redis_client import DeltaRateLimiter, close_redis, get_redis, init_redis
from shared.schemas.aliases import Mode
from shared.schemas.candle import Candle
from shared.schemas.config_loader import load_strategy_config
from worker.cycle import run_cycle
from worker.data.candle_buffer import get_default_buffer
from worker.data.delta_ws import DEFAULT_SYMBOLS, DEFAULT_TIMEFRAMES, DeltaWebSocketClient
from worker.data.redis_health import RedisHealthMonitor
from worker.data.rest_client import DeltaRestClient, set_default_rest_client
from worker.data.warmup import warmup_buffer
from worker.db import close_pool
from worker.execution import (
    LIQUIDATION_MONITOR_INTERVAL_SECONDS,
    RECONCILE_INTERVAL_SECONDS,
    DeltaOrderClient,
    monitor_liquidations,
    reconcile_orders_and_positions,
    set_default_delta_client,
)
from worker.risk.startup_products import init_startup_products
from worker.scheduler import create_scheduler, register_interval_job, register_mode_job
from worker.startup import perform_startup_checks

__all__ = ["MODES", "main", "make_cycle_fn"]

MODES: tuple[Mode, ...] = ("scalping", "intraday", "swing")
_SHUTDOWN_SIGNALS: tuple[signal.Signals, ...] = (signal.SIGINT, signal.SIGTERM)
_CANDLE_LOG_EVERY = 100


def make_cycle_fn(mode: Mode) -> Callable[[], Awaitable[None]]:
    """Build the async cycle coroutine binding a per-cycle trace_id."""

    async def _cycle() -> None:
        trace_id = uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(trace_id=trace_id, mode=mode)
        try:
            await run_cycle(mode)
        finally:
            structlog.contextvars.clear_contextvars()

    return _cycle


def _install_signal_handlers(
    loop: asyncio.AbstractEventLoop,
    stop_event: asyncio.Event,
) -> None:
    """Register SIGINT/SIGTERM handlers with a Windows-safe signal fallback."""

    def _on_signal(_signum: int, _frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(stop_event.set)

    for sig in _SHUTDOWN_SIGNALS:
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            signal.signal(sig, _on_signal)


async def main(stop_event: asyncio.Event | None = None) -> None:
    """Load environment, configure logging, run startup checks, and run the scheduler."""
    load_dotenv()
    configure_logging()
    logger = get_logger(__name__)
    event = stop_event if stop_event is not None else asyncio.Event()
    ws_client: DeltaWebSocketClient | None = None
    ws_task: asyncio.Task[None] | None = None
    health_monitor: RedisHealthMonitor | None = None
    health_task: asyncio.Task[None] | None = None
    delta_order_client: DeltaOrderClient | None = None

    try:
        await perform_startup_checks()
        await init_redis()
        rate_limiter = DeltaRateLimiter(get_redis())
        rest_client = DeltaRestClient(rate_limiter=rate_limiter)
        set_default_rest_client(rest_client)
        await init_startup_products(rest_client)
        delta_order_client = DeltaOrderClient.from_env(rate_limiter=rate_limiter)
        set_default_delta_client(delta_order_client)
        buffer = get_default_buffer()
        await warmup_buffer(rest_client, buffer, DEFAULT_SYMBOLS, DEFAULT_TIMEFRAMES)
        scheduler = create_scheduler()

        for mode in MODES:
            cfg = load_strategy_config(mode)
            register_mode_job(scheduler, mode, cfg.cycle_seconds, make_cycle_fn(mode))
        register_interval_job(
            scheduler,
            "reconcile_orders",
            RECONCILE_INTERVAL_SECONDS,
            lambda: reconcile_orders_and_positions(),
        )
        register_interval_job(
            scheduler,
            "monitor_liquidations",
            LIQUIDATION_MONITOR_INTERVAL_SECONDS,
            lambda: monitor_liquidations(),
        )

        candle_counts: dict[tuple[str, str], int] = {}

        async def _on_candle(candle: Candle) -> None:
            buffer.add_candle(candle)
            key = (candle.symbol, candle.timeframe)
            count = candle_counts.get(key, 0) + 1
            candle_counts[key] = count
            if count == 1 or count % _CANDLE_LOG_EVERY == 0:
                logger.info(
                    "ws_candle_received",
                    symbol=candle.symbol,
                    timeframe=candle.timeframe,
                    ts_utc=candle.ts_utc.isoformat(),
                    count=count,
                )

        scheduler.start()
        ws_client = DeltaWebSocketClient(on_candle=_on_candle, rest_client=rest_client)
        ws_task = asyncio.create_task(ws_client.run(), name="delta_ws")
        health_monitor = RedisHealthMonitor(get_redis())
        health_task = asyncio.create_task(health_monitor.run(), name="redis_health")
        _install_signal_handlers(asyncio.get_running_loop(), event)
        logger.info("worker_started", modes=len(MODES))

        await event.wait()
        logger.info("worker_shutdown_requested")
        scheduler.shutdown(wait=True)
        logger.info("worker_shutdown_complete")
    finally:
        if ws_client is not None:
            await ws_client.stop()
        if ws_task is not None:
            ws_task.cancel()
            await asyncio.gather(ws_task, return_exceptions=True)
            logger.info("ws_client_stopped")
        if health_monitor is not None:
            health_monitor.stop()
        if health_task is not None:
            health_task.cancel()
            await asyncio.gather(health_task, return_exceptions=True)
            logger.info("redis_health_stopped")
        await close_redis()
        await close_pool()
        set_default_delta_client(None)
        if delta_order_client is not None:
            await delta_order_client.close()


if __name__ == "__main__":
    asyncio.run(main())
