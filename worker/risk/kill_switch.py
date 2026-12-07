"""Persistent kill-switch state machine backed by singleton PostgreSQL system_state.

Implements the exact 6 allowed transitions across NORMAL, HALTED_AUTO, HALTED_MANUAL,
and RECOVERING while honoring db/migrations/0002_support_tables.sql CHECK invariants:
- RECOVERING keeps halt_reason and halt_triggered_at intact with halt_cleared_* = NULL.
- -> NORMAL preserves halt_triggered_at, clears halt_reason = NULL, and sets
  halt_cleared_at = NOW() and halt_cleared_by = $cleared_by atomically.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import StrEnum

from shared.constants.db import SYSTEM_STATE_SINGLETON_ID
from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from worker.db import execute, fetch_one
from worker.risk.models import HaltStateSnapshot
from worker.risk.portfolio_risk import (
    check_portfolio_limits,
    compute_portfolio_risk_state,
    get_ist_day_start_utc,
    get_ist_week_start_utc,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "AUTO_RESUMABLE_REASONS",
    "AUTO_RESUME_CLEARED_BY",
    "AUTO_RESUME_COOLDOWN",
    "InvalidTransitionError",
    "KillSwitchState",
    "auto_resume_check",
    "can_auto_resume",
    "log_reconciliation_failed",
    "read_current_state",
    "transition_to_halted_auto",
    "transition_to_halted_manual",
    "transition_to_normal",
    "transition_to_recovering",
]


class KillSwitchState(StrEnum):
    """Canonical kill-switch state names matching system_state.state."""

    NORMAL = "NORMAL"
    HALTED_AUTO = "HALTED_AUTO"
    HALTED_MANUAL = "HALTED_MANUAL"
    RECOVERING = "RECOVERING"


class InvalidTransitionError(Exception):
    """Raised when a caller requests a forbidden kill-switch state transition."""


ALLOWED_TRANSITIONS: frozenset[tuple[KillSwitchState, KillSwitchState]] = frozenset(
    {
        (KillSwitchState.NORMAL, KillSwitchState.HALTED_AUTO),
        (KillSwitchState.NORMAL, KillSwitchState.HALTED_MANUAL),
        (KillSwitchState.HALTED_AUTO, KillSwitchState.RECOVERING),
        (KillSwitchState.HALTED_MANUAL, KillSwitchState.RECOVERING),
        (KillSwitchState.HALTED_AUTO, KillSwitchState.NORMAL),
        (KillSwitchState.RECOVERING, KillSwitchState.NORMAL),
    }
)

AUTO_RESUMABLE_REASONS: frozenset[ReasonCode] = frozenset(
    {
        ReasonCode.DAILY_LOSS_2PCT,
        ReasonCode.WEEKLY_LOSS_5PCT,
    }
)

AUTO_RESUME_COOLDOWN = timedelta(hours=1)
AUTO_RESUME_CLEARED_BY = "auto_resume_dd_reset"
_CLEARED_BY_MAX_LEN = 100

_SQL_READ_SYSTEM_STATE = """
SELECT state,
       trading_halted,
       halt_reason,
       halt_triggered_at,
       halt_cleared_at,
       halt_cleared_by,
       ts_utc
FROM system_state
WHERE id = $1
"""

_SQL_TRANSITION_TO_HALTED = """
UPDATE system_state
SET state = $1,
    trading_halted = true,
    halt_reason = $2,
    halt_triggered_at = NOW(),
    halt_cleared_at = NULL,
    halt_cleared_by = NULL,
    ts_utc = NOW(),
    updated_at = NOW()
WHERE id = $3
  AND state = $4
"""

_SQL_TRANSITION_TO_RECOVERING = """
UPDATE system_state
SET state = $1,
    trading_halted = true,
    halt_cleared_at = NULL,
    halt_cleared_by = NULL,
    ts_utc = NOW(),
    updated_at = NOW()
WHERE id = $2
  AND state = $3
"""

_SQL_TRANSITION_TO_NORMAL = """
UPDATE system_state
SET state = $1,
    trading_halted = false,
    halt_reason = NULL,
    halt_cleared_at = NOW(),
    halt_cleared_by = $2,
    ts_utc = NOW(),
    updated_at = NOW()
WHERE id = $3
  AND state = $4
"""

logger = get_logger(__name__)


def _ensure_utc(value: datetime) -> datetime:
    """Validate timezone-aware datetime and normalize to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC)


def _validate_actor(actor: str, field_name: str) -> str:
    """Validate non-empty operator/caller identifier within DB column bounds."""
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > _CLEARED_BY_MAX_LEN:
        raise ValueError(f"{field_name} must be 1..{_CLEARED_BY_MAX_LEN} non-whitespace chars")
    return cleaned


def _parse_update_count(status: str) -> int:
    """Extract affected row count from asyncpg command status tag such as 'UPDATE 1'."""
    try:
        return int(status.rsplit(" ", 1)[-1])
    except (ValueError, IndexError):
        return 0


def _validate_transition(current: KillSwitchState, target: KillSwitchState) -> None:
    """Enforce ALLOWED_TRANSITIONS, raising InvalidTransitionError on forbidden jumps."""
    if (current, target) not in ALLOWED_TRANSITIONS:
        raise InvalidTransitionError(f"Forbidden kill-switch transition: {current} -> {target}")


def log_reconciliation_failed(detail: str = "") -> None:
    """Log reconciliation failure while remaining safely in RECOVERING (never HALTED_*)."""
    logger.error("reconciliation_failed_staying_recovering", detail=detail)


async def read_current_state(now_utc: datetime | None = None) -> HaltStateSnapshot:
    """Read singleton system_state; fail-closed to synthetic HALTED_AUTO on DB error/missing."""
    effective_now = _ensure_utc(now_utc) if now_utc is not None else datetime.now(UTC)

    try:
        row = await fetch_one(_SQL_READ_SYSTEM_STATE, SYSTEM_STATE_SINGLETON_ID)
        if row is None:
            raise RuntimeError("system_state_missing")
        raw_reason = row["halt_reason"]
        parsed_reason = ReasonCode(str(raw_reason)) if raw_reason is not None else None
        parsed_state = KillSwitchState(str(row["state"]))
        return HaltStateSnapshot(
            state=parsed_state.value,
            trading_halted=bool(row["trading_halted"]),
            halt_reason=parsed_reason,
            halt_triggered_at=row["halt_triggered_at"],
            halt_cleared_at=row["halt_cleared_at"],
            halt_cleared_by=row["halt_cleared_by"],
            ts_utc=row["ts_utc"],
        )
    except Exception as exc:
        logger.error(
            "state_read_failed_fail_closed",
            error=str(exc),
            fallback_reason=ReasonCode.TRADING_HALTED,
        )
        return HaltStateSnapshot(
            state="HALTED_AUTO",
            trading_halted=True,
            halt_reason=ReasonCode.TRADING_HALTED,
            halt_triggered_at=None,
            halt_cleared_at=None,
            halt_cleared_by=None,
            ts_utc=effective_now,
        )


async def transition_to_halted_auto(reason: ReasonCode) -> bool:
    """Transition NORMAL -> HALTED_AUTO atomically; return False on concurrent race loss."""
    snapshot = await read_current_state()
    current = KillSwitchState(snapshot.state)
    _validate_transition(current, KillSwitchState.HALTED_AUTO)

    status = await execute(
        _SQL_TRANSITION_TO_HALTED,
        KillSwitchState.HALTED_AUTO.value,
        reason.value,
        SYSTEM_STATE_SINGLETON_ID,
        KillSwitchState.NORMAL.value,
    )
    if _parse_update_count(status) == 0:
        logger.warning(
            "concurrent_transition_lost",
            from_state=current,
            target_state=KillSwitchState.HALTED_AUTO,
            reason=reason,
        )
        return False

    logger.error("kill_switch_auto_halt", reason=reason)
    return True


async def transition_to_halted_manual(triggered_by: str) -> bool:
    """Transition NORMAL -> HALTED_MANUAL atomically; return False on concurrent race loss."""
    actor = _validate_actor(triggered_by, "triggered_by")
    snapshot = await read_current_state()
    current = KillSwitchState(snapshot.state)
    _validate_transition(current, KillSwitchState.HALTED_MANUAL)

    status = await execute(
        _SQL_TRANSITION_TO_HALTED,
        KillSwitchState.HALTED_MANUAL.value,
        ReasonCode.MANUAL_HALT.value,
        SYSTEM_STATE_SINGLETON_ID,
        KillSwitchState.NORMAL.value,
    )
    if _parse_update_count(status) == 0:
        logger.warning(
            "concurrent_transition_lost",
            from_state=current,
            target_state=KillSwitchState.HALTED_MANUAL,
            triggered_by=actor,
        )
        return False

    logger.warning("kill_switch_manual_halt", triggered_by=actor, reason=ReasonCode.MANUAL_HALT)
    return True


async def transition_to_recovering(resumed_by: str) -> bool:
    """Transition HALTED_* -> RECOVERING preserving halt metadata and NULL clear columns."""
    actor = _validate_actor(resumed_by, "resumed_by")
    snapshot = await read_current_state()
    current = KillSwitchState(snapshot.state)
    _validate_transition(current, KillSwitchState.RECOVERING)

    status = await execute(
        _SQL_TRANSITION_TO_RECOVERING,
        KillSwitchState.RECOVERING.value,
        SYSTEM_STATE_SINGLETON_ID,
        current.value,
    )
    if _parse_update_count(status) == 0:
        logger.warning(
            "concurrent_transition_lost",
            from_state=current,
            target_state=KillSwitchState.RECOVERING,
            resumed_by=actor,
        )
        return False

    logger.info("kill_switch_recovering", from_state=current, resumed_by=actor)
    return True


async def transition_to_normal(cleared_by: str) -> bool:
    """Transition RECOVERING (or auto-resumable HALTED_AUTO) -> NORMAL atomically."""
    actor = _validate_actor(cleared_by, "cleared_by")
    snapshot = await read_current_state()
    current = KillSwitchState(snapshot.state)
    _validate_transition(current, KillSwitchState.NORMAL)

    if (
        current == KillSwitchState.HALTED_AUTO
        and snapshot.halt_reason not in AUTO_RESUMABLE_REASONS
    ):
        raise InvalidTransitionError(
            f"Direct HALTED_AUTO -> NORMAL forbidden for reason={snapshot.halt_reason}; "
            "manual resume through RECOVERING required"
        )

    status = await execute(
        _SQL_TRANSITION_TO_NORMAL,
        KillSwitchState.NORMAL.value,
        actor,
        SYSTEM_STATE_SINGLETON_ID,
        current.value,
    )
    if _parse_update_count(status) == 0:
        logger.warning(
            "concurrent_transition_lost",
            from_state=current,
            target_state=KillSwitchState.NORMAL,
            cleared_by=actor,
        )
        return False

    logger.info("kill_switch_recovered", from_state=current, cleared_by=actor)
    return True


def can_auto_resume(
    halt_triggered_at: datetime | None,
    now_utc: datetime | None,
    halt_reason: ReasonCode | str | None,
) -> bool:
    """Check IST window rollover and >= 1h cooldown for DAILY_LOSS_2PCT / WEEKLY_LOSS_5PCT."""
    if halt_triggered_at is None or halt_reason is None:
        return False

    trigger_utc = _ensure_utc(halt_triggered_at)
    effective_now = _ensure_utc(now_utc) if now_utc is not None else datetime.now(UTC)

    reason_str = str(halt_reason)
    if reason_str == ReasonCode.DAILY_LOSS_2PCT:
        if get_ist_day_start_utc(effective_now) <= get_ist_day_start_utc(trigger_utc):
            return False
    elif reason_str == ReasonCode.WEEKLY_LOSS_5PCT:
        if get_ist_week_start_utc(effective_now) <= get_ist_week_start_utc(trigger_utc):
            return False
    else:
        return False

    return (effective_now - trigger_utc) >= AUTO_RESUME_COOLDOWN


async def auto_resume_check(now_utc: datetime | None = None) -> bool:
    """Auto-resume HALTED_AUTO -> NORMAL for daily/weekly DD halts once reset & within limits."""
    effective_now = _ensure_utc(now_utc) if now_utc is not None else datetime.now(UTC)
    snapshot = await read_current_state(now_utc=effective_now)
    if snapshot.state != KillSwitchState.HALTED_AUTO:
        return False

    if not can_auto_resume(snapshot.halt_triggered_at, effective_now, snapshot.halt_reason):
        return False

    risk_state = await compute_portfolio_risk_state(now_utc=effective_now)
    if risk_state is None:
        return False

    verdict = check_portfolio_limits(risk_state)
    if not verdict.allowed:
        return False

    resumed = await transition_to_normal(AUTO_RESUME_CLEARED_BY)
    if resumed:
        logger.info("auto_resume_succeeded", reason=snapshot.halt_reason)
    return resumed
