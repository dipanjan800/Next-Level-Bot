"""Redis + PostgreSQL hysteresis state persistence and snapshot audit writer."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import redis.asyncio as aioredis

from shared.logging_config import get_logger
from shared.redis_client import get_redis
from shared.schemas.aliases import Mode
from shared.schemas.strategy_config import StrategyConfig
from worker.db import execute, fetch_one

if TYPE_CHECKING:
    from worker.strategy.regime import RegimeClassification

__all__ = [
    "REGIME_STATE_KEY_PREFIX",
    "REGIME_STATE_STALENESS_HOURS",
    "build_regime_state_key",
    "get_previous_state",
    "save_snapshot",
    "save_state",
]

REGIME_STATE_KEY_PREFIX = "regime_state"
REGIME_STATE_STALENESS_HOURS = 24
_ADX_PRECISION = 2
_ADX_MAX = 100.0
_TIMEFRAME_TO_MODE: dict[str, Mode] = {
    "5m": "scalping",
    "15m": "intraday",
    "1h": "swing",
}

_SQL_LATEST_REGIME_SNAPSHOT = """
SELECT regime, hysteresis_state, ts_utc
FROM regime_snapshots
WHERE symbol = $1 AND mode = $2
ORDER BY ts_utc DESC
LIMIT 1
"""

_SQL_INSERT_REGIME_SNAPSHOT = """
INSERT INTO regime_snapshots (
    symbol,
    mode,
    regime,
    adx_value,
    hysteresis_state,
    upper_tf_regime,
    mtf_aligned,
    config_version,
    ts_utc
)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
"""

logger = get_logger(__name__)


def build_regime_state_key(symbol: str, timeframe: str) -> str:
    """Return Redis key holding hysteresis state for a (symbol, timeframe) pair."""
    return f"{REGIME_STATE_KEY_PREFIX}:{symbol}:{timeframe}"


def _is_stale(ts_value: object, *, now: datetime | None = None) -> bool:
    """Return True if timestamp is missing, unparseable, or older than 24 hours."""
    if ts_value is None:
        return True
    try:
        if isinstance(ts_value, datetime):
            parsed = ts_value if ts_value.tzinfo is not None else ts_value.replace(tzinfo=UTC)
        elif isinstance(ts_value, str):
            parsed = datetime.fromisoformat(ts_value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
        else:
            return True
    except ValueError:
        return True

    reference = now or datetime.now(UTC)
    return (reference - parsed) > timedelta(hours=REGIME_STATE_STALENESS_HOURS)


async def get_previous_state(
    symbol: str,
    timeframe: str,
    *,
    redis_client: aioredis.Redis | None = None,
) -> dict[str, Any] | None:
    """Load previous hysteresis state from Redis with PG fallback and 24h staleness guard."""
    key = build_regime_state_key(symbol, timeframe)
    try:
        client = redis_client or get_redis()
        raw = await client.get(key)
    except Exception as exc:
        logger.debug(
            "regime_state_redis_read_failed",
            symbol=symbol,
            timeframe=timeframe,
            error_type=type(exc).__name__,
        )
        raw = None

    if raw is not None:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(payload, dict) or _is_stale(payload.get("updated_at")):
            return None
        return payload

    mode = _TIMEFRAME_TO_MODE.get(timeframe)
    if mode is None:
        return None

    try:
        row = await fetch_one(_SQL_LATEST_REGIME_SNAPSHOT, symbol, mode)
    except Exception as exc:
        logger.debug(
            "regime_state_pg_fallback_failed",
            symbol=symbol,
            timeframe=timeframe,
            error_type=type(exc).__name__,
        )
        return None

    if row is None:
        return None

    row_dict = dict(row)
    if "ts_utc" in row_dict and _is_stale(row_dict.get("ts_utc")):
        return None

    return {
        "regime": str(row_dict["regime"]),
        "hysteresis_state": str(row_dict["hysteresis_state"]),
    }


async def save_state(
    symbol: str,
    timeframe: str,
    state: dict[str, Any],
    *,
    redis_client: aioredis.Redis | None = None,
) -> None:
    """Persist hysteresis state in Redis without TTL; logs ERROR without raising on failure."""
    key = build_regime_state_key(symbol, timeframe)
    payload = dict(state)
    if not payload.get("updated_at"):
        payload["updated_at"] = datetime.now(UTC).isoformat()

    try:
        client = redis_client or get_redis()
        await client.set(key, json.dumps(payload))
    except Exception as exc:
        logger.error(
            "regime_state_save_failed",
            symbol=symbol,
            timeframe=timeframe,
            error_type=type(exc).__name__,
        )


async def save_snapshot(
    classification: RegimeClassification,
    cfg: StrategyConfig,
    *,
    ts_utc: datetime | None = None,
) -> None:
    """Insert an audit row into regime_snapshots; logs WARNING on DB failure."""
    bounded_adx = round(max(0.0, min(_ADX_MAX, classification.adx_value)), _ADX_PRECISION)
    snapshot_ts = ts_utc or datetime.now(UTC)

    try:
        await execute(
            _SQL_INSERT_REGIME_SNAPSHOT,
            classification.symbol,
            classification.mode,
            classification.regime,
            bounded_adx,
            classification.hysteresis_state,
            classification.upper_tf_regime,
            classification.mtf_aligned,
            cfg.config_version,
            snapshot_ts,
        )
    except Exception as exc:
        logger.warning(
            "regime_snapshot_write_failed",
            symbol=classification.symbol,
            mode=classification.mode,
            error_type=type(exc).__name__,
        )
