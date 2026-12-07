"""Multi-timeframe conflict resolver enforcing upper-TF (1h) precedence."""

from __future__ import annotations

from dataclasses import replace

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from shared.schemas.aliases import Mode
from shared.schemas.config_loader import load_strategy_config
from shared.schemas.strategy_config import StrategyConfig
from worker.data.candle_buffer import CandleBuffer
from worker.gates.indicators import MIN_CANDLES_FOR_REGIME
from worker.strategy.regime import RegimeClassification, classify_regime

__all__ = [
    "MTFConflictError",
    "UPPER_TIMEFRAME_BY_MODE",
    "check_mtf_alignment",
    "is_mtf_aligned",
]

UPPER_TIMEFRAME_BY_MODE: dict[Mode, str | None] = {
    "scalping": "1h",
    "intraday": "1h",
    "swing": None,
}

_SWING_CONFIG_MODE: Mode = "swing"

logger = get_logger(__name__)


class MTFConflictError(Exception):
    """Raised when every gate/regime-passing symbol conflicts with its upper timeframe."""

    def __init__(
        self,
        conflicts: dict[str, dict[str, str | None]] | None = None,
        reason_code: ReasonCode = ReasonCode.MTF_CONFLICT_CANCELLED,
    ) -> None:
        self.reason_code = reason_code
        self.conflicts = conflicts or {}
        super().__init__(reason_code.value)


def is_mtf_aligned(lower: RegimeClassification, upper: RegimeClassification) -> bool:
    """Evaluate conservative MTF matrix: non-trending lower setups are never MTF-cancelled."""
    if lower.regime != "TRENDING":
        return True
    if lower.direction == "FLAT":
        return False
    return upper.regime == "TRENDING" and upper.direction == lower.direction


async def check_mtf_alignment(
    classifications: list[RegimeClassification],
    mode: Mode,
    buffer: CandleBuffer,
    *,
    upper_cfg: StrategyConfig | None = None,
) -> tuple[list[RegimeClassification], dict[str, dict[str, str | None]]]:
    """Compare lower-TF classifications against read-only 1h regime; return verdicts."""
    upper_tf = UPPER_TIMEFRAME_BY_MODE[mode]
    if upper_tf is None:
        resolved = [
            replace(item, upper_tf_regime=None, mtf_aligned=True) for item in classifications
        ]
        return resolved, {}

    resolved_upper_cfg = upper_cfg or load_strategy_config(_SWING_CONFIG_MODE)
    resolved_items: list[RegimeClassification] = []
    conflicts: dict[str, dict[str, str | None]] = {}

    for item in classifications:
        upper_candles = buffer.get_candles(
            item.symbol,
            upper_tf,
            min_required=MIN_CANDLES_FOR_REGIME,
        )
        # Read-only upper-TF classification: never writes 1h Redis hysteresis or DB snapshots.
        upper = await classify_regime(
            item.symbol,
            upper_tf,
            resolved_upper_cfg,
            candles=upper_candles,
        )
        aligned = is_mtf_aligned(item, upper)
        updated = replace(
            item,
            upper_tf_regime=upper.regime,
            mtf_aligned=aligned,
        )
        resolved_items.append(updated)

        if not aligned:
            conflict_detail: dict[str, str | None] = {
                "lower_regime": item.regime,
                "upper_regime": upper.regime,
                "lower_direction": item.direction,
                "upper_direction": upper.direction,
            }
            conflicts[item.symbol] = conflict_detail
            logger.warning(
                "mtf_conflict_cancelled",
                symbol=item.symbol,
                mode=mode,
                reason_code=ReasonCode.MTF_CONFLICT_CANCELLED.value,
                **conflict_detail,
            )

    return resolved_items, conflicts
