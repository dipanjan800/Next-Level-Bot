"""Deterministic trading cycle scaffold with fail-closed DB halt check.

Executes per scheduled tick (scalping 60s, intraday 180s, swing 600s).
Verifies system_state.trading_halted against PostgreSQL before running
downstream pipeline stages, and contains stage/DB exceptions so the
APScheduler worker survives to the next cycle.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

import redis.asyncio as aioredis

from shared.constants.db import SYSTEM_STATE_SINGLETON_ID
from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import DEFAULT_EQUITY_INR, DEFAULT_STARTUP_SL_PCT
from shared.logging_config import get_logger
from shared.redis_client import get_redis
from shared.schemas.advisory import Advisory
from shared.schemas.aliases import Mode
from shared.schemas.candle import Candle
from shared.schemas.config_loader import load_strategy_config
from shared.schemas.strategy_signal import StrategySignal
from shared.schemas.structure import StructureState
from worker.advisory.health import on_llm_failure, on_llm_success
from worker.advisory.llm_advisory import generate_llm_advisory
from worker.advisory.ollama import OllamaClient
from worker.advisory.openrouter import OpenRouterClient
from worker.advisory.provider import ChainedLLMClient, LLMClient
from worker.advisory.quota import check_and_increment_quota
from worker.advisory.state import save_advisory
from worker.advisory.template import build_template_advisory
from worker.data.candle_buffer import get_default_buffer
from worker.data.delta_ws import DEFAULT_SYMBOLS
from worker.data.rest_client import get_default_rest_client
from worker.db import execute, fetch_one
from worker.execution import (
    KILL_API_ERRORS_THRESHOLD,
    BracketExecutionError,
    OrderResult,
    compute_client_order_id,
    get_default_delta_client,
    is_client_order_id_used,
    record_order_failure,
    record_order_success,
)
from worker.gates.data_quality import DataQualityError, check_data_quality
from worker.gates.gate_cache import compute_gate_cache_ttl, get_cached_gate, set_cached_gate
from worker.gates.indicators import MIN_CANDLES_FOR_INDICATORS, compute_indicators
from worker.gates.macro_blackout import MacroBlackoutError, find_active_blackout_event
from worker.gates.pre_trade import GateBlockedError, check_pre_trade_gate
from worker.risk.correlation import check_correlation_cap, compute_correlations
from worker.risk.eligibility import check_instrument_eligibility
from worker.risk.funding import check_funding_rate
from worker.risk.kill_switch import (
    InvalidTransitionError,
    KillSwitchState,
    auto_resume_check,
    read_current_state,
    transition_to_halted_auto,
)
from worker.risk.models import EligibleSignal, PortfolioRiskState, PositionIntent
from worker.risk.portfolio_risk import check_portfolio_limits, compute_portfolio_risk_state
from worker.risk.position_sizer import compute_position_size
from worker.risk.startup_products import PRODUCT_REGISTRY
from worker.strategy import evaluate_with_guards, get_strategy
from worker.strategy.mtf_resolver import MTFConflictError, check_mtf_alignment
from worker.strategy.regime import RegimeClassification, RegimeNoTradeError, classify_regime
from worker.strategy.regime_state import save_snapshot, save_state
from worker.strategy.structure import StructureNoConfluenceError, detect_structure
from worker.strategy.structure_state import save_structure_snapshot

__all__ = ["SYSTEM_STATE_SINGLETON_ID", "run_cycle"]

_SQL_HALT_CHECK = "SELECT trading_halted, halt_reason FROM system_state WHERE id = $1"
_SQL_INSERT_TRADE = """
INSERT INTO trades (
    client_order_id,
    symbol,
    mode,
    side,
    qty,
    entry_price,
    sl_price,
    tp_price,
    leverage,
    status,
    broker_order_id,
    config_version,
    opened_at
) VALUES (
    $1, $2, $3, $4, $5, $6, $7, $8, $9, 'OPEN', $10, $11, $12
)
"""

_PLACEHOLDER_SYMBOL = "ETHUSD"
_PLACEHOLDER_OPEN = 3000.0
_PLACEHOLDER_HIGH = 3010.0
_PLACEHOLDER_LOW = 2990.0
_PLACEHOLDER_CLOSE = 3005.0
_PLACEHOLDER_VOLUME = 100.0

logger = get_logger(__name__)


def _get_stage_candles(_mode: Mode, timeframe: str) -> list[Candle]:
    """Return a temporary fresh synthetic candle until Task 5.3 wires live buffers."""
    return [
        Candle(
            symbol=_PLACEHOLDER_SYMBOL,
            timeframe=timeframe,
            ts_utc=datetime.now(UTC),
            open=_PLACEHOLDER_OPEN,
            high=_PLACEHOLDER_HIGH,
            low=_PLACEHOLDER_LOW,
            close=_PLACEHOLDER_CLOSE,
            volume=_PLACEHOLDER_VOLUME,
        )
    ]


async def _stage_data(mode: Mode) -> None:
    """Check macro blackout window and candle data quality before indicator stages."""
    event = find_active_blackout_event()
    if event is not None:
        logger.warning(
            "macro_blackout_active",
            mode=mode,
            event_name=event.name,
            reason_code=ReasonCode.MACRO_BLACKOUT.value,
        )
        raise MacroBlackoutError(event.name)

    cfg = load_strategy_config(mode)
    candles = _get_stage_candles(mode, cfg.timeframe)
    reason = check_data_quality(candles, cfg.timeframe)
    if reason is not None:
        logger.warning(
            "data_quality_failed",
            mode=mode,
            timeframe=cfg.timeframe,
            reason_code=reason,
        )
        raise DataQualityError(reason)
    logger.info("cycle_stage", stage="data", mode=mode, status="validated")


async def _stage_gate(mode: Mode) -> list[str]:
    """Evaluate per-symbol deterministic pre-trade gates with Redis caching."""
    cfg = load_strategy_config(mode)
    ttl = compute_gate_cache_ttl(cfg.cycle_seconds)
    passed_symbols: list[str] = []
    blocked_symbols: list[str] = []
    blocked_reasons: dict[str, str] = {}

    for symbol in DEFAULT_SYMBOLS:
        cached = await get_cached_gate(symbol, cfg.timeframe, cfg.config_version)
        if cached is not None:
            passed = bool(cached["passed"])
        else:
            candles = get_default_buffer().get_candles(
                symbol,
                cfg.timeframe,
                min_required=MIN_CANDLES_FOR_INDICATORS,
            )
            if candles is None:
                passed = False
                indicators: dict[str, float] = {}
            else:
                reason, indicators = check_pre_trade_gate(candles, cfg.gate)
                passed = reason is None
            await set_cached_gate(
                symbol,
                cfg.timeframe,
                cfg.config_version,
                {
                    "passed": passed,
                    "indicators": indicators,
                    "reason": None if passed else ReasonCode.GATE_BLOCKED.value,
                },
                ttl=ttl,
            )

        if passed:
            passed_symbols.append(symbol)
        else:
            blocked_symbols.append(symbol)
            blocked_reasons[symbol] = ReasonCode.GATE_BLOCKED.value
            logger.debug("gate_blocked_symbol", symbol=symbol, mode=mode)

    logger.info(
        "cycle_stage",
        stage="gate",
        mode=mode,
        passed_symbols=passed_symbols,
        blocked_symbols=blocked_symbols,
        blocked_reasons=blocked_reasons,
    )
    if not passed_symbols:
        raise GateBlockedError()
    return passed_symbols


async def _stage_regime(
    mode: Mode,
    passed_symbols: list[str] | None = None,
) -> list[RegimeClassification]:
    """Classify market regime per gate-passed symbol, persisting hysteresis & snapshots."""
    cfg = load_strategy_config(mode)
    buffer = get_default_buffer()
    target_symbols = passed_symbols if passed_symbols is not None else list(DEFAULT_SYMBOLS)
    classifications: list[RegimeClassification] = []

    for symbol in target_symbols:
        classification = await classify_regime(
            symbol,
            cfg.timeframe,
            cfg,
            buffer=buffer,
        )
        await save_state(
            symbol,
            cfg.timeframe,
            {
                "regime": classification.regime,
                "hysteresis_state": classification.hysteresis_state,
                "adx_value": classification.adx_value,
            },
        )
        classifications.append(classification)

    logger.info(
        "cycle_stage",
        stage="regime",
        mode=mode,
        classifications={
            item.symbol: {
                "regime": item.regime,
                "direction": item.direction,
                "hysteresis_state": item.hysteresis_state,
            }
            for item in classifications
        },
    )
    if not classifications or all(c.regime == "NO_TRADE_ZONE" for c in classifications):
        raise RegimeNoTradeError()
    return classifications


async def _stage_mtf(
    mode: Mode,
    classifications: list[RegimeClassification],
) -> list[RegimeClassification]:
    """Resolve MTF conflicts against upper TF (1h), persist regime_snapshots, and filter setups."""
    cfg = load_strategy_config(mode)
    buffer = get_default_buffer()
    resolved, conflicts = await check_mtf_alignment(classifications, mode, buffer)

    for item in resolved:
        await save_snapshot(item, cfg)

    aligned = [c for c in resolved if c.mtf_aligned and c.regime != "NO_TRADE_ZONE"]
    logger.info(
        "cycle_stage",
        stage="mtf",
        mode=mode,
        aligned_symbols=[c.symbol for c in aligned],
        conflicted_symbols=list(conflicts),
        conflicts=conflicts,
    )
    if not aligned:
        raise MTFConflictError(conflicts)
    return aligned


async def _stage_structure(
    mode: Mode,
    aligned_classifications: list[RegimeClassification] | None = None,
) -> list[StructureState]:
    """Detect sweep + unmitigated OB confluence per MTF-aligned symbol."""
    cfg = load_strategy_config(mode)
    buffer = get_default_buffer()
    target_symbols = (
        [item.symbol for item in aligned_classifications]
        if aligned_classifications is not None
        else list(DEFAULT_SYMBOLS)
    )
    passed_structures: list[StructureState] = []
    no_confluence: list[str] = []

    for symbol in target_symbols:
        candles = buffer.get_candles(
            symbol,
            cfg.timeframe,
            min_required=MIN_CANDLES_FOR_INDICATORS,
        )
        structure = detect_structure(symbol, mode, candles or [], cfg.structure)
        await save_structure_snapshot(structure, cfg)
        if structure.signal == "NONE":
            no_confluence.append(symbol)
        else:
            passed_structures.append(structure)

    logger.info(
        "cycle_stage",
        stage="structure",
        mode=mode,
        with_symbols=[item.symbol for item in passed_structures],
        no_confluence=no_confluence,
    )
    if not passed_structures:
        raise StructureNoConfluenceError(no_confluence)
    return passed_structures


def _safe_get_redis() -> aioredis.Redis | None:
    """Return initialized Redis client or None cleanly in offline/test contexts."""
    try:
        return get_redis()
    except RuntimeError:
        return None


async def _stage_strategy(
    mode: Mode,
    structures: list[StructureState],
    aligned_classifications: list[RegimeClassification],
) -> list[tuple[str, StrategySignal]]:
    """Instantiate registered Strategy for mode and evaluate each passing structure."""
    try:
        strategy_cls = get_strategy(mode)
    except KeyError:
        logger.info(
            "cycle_stage",
            stage="strategy",
            status="unregistered_mode_skipped",
            mode=mode,
        )
        return []

    cfg = load_strategy_config(mode)
    strategy = strategy_cls(cfg)
    buffer = get_default_buffer()
    regime_by_symbol = {item.symbol: item for item in aligned_classifications}
    signal_pairs: list[tuple[str, StrategySignal]] = []

    for structure in structures:
        candles = buffer.get_candles(structure.symbol, cfg.timeframe)
        if candles is None:
            continue
        regime = regime_by_symbol.get(structure.symbol)
        if regime is None:
            continue
        signal = await evaluate_with_guards(strategy, candles, regime, structure)
        signal_pairs.append((structure.symbol, signal))

    signals = [sig for _, sig in signal_pairs]
    logger.info(
        "cycle_stage",
        stage="strategy",
        mode=mode,
        signals_count=len(signals),
        long_count=sum(1 for sig in signals if sig.signal == "LONG"),
        short_count=sum(1 for sig in signals if sig.signal == "SHORT"),
        none_count=sum(1 for sig in signals if sig.signal == "NONE"),
    )
    return signal_pairs


async def _stage_eligibility(
    mode: Mode,
    signal_pairs: list[tuple[str, StrategySignal]],
    current_positions: Sequence[dict[str, Any]] | None = None,
) -> list[EligibleSignal]:
    """Filter actionable signals through instrument, funding, and correlation guards."""
    cfg = load_strategy_config(mode)
    positions = list(current_positions) if current_positions is not None else []
    buffer = get_default_buffer()
    rest_client = get_default_rest_client()
    eligible_signals: list[EligibleSignal] = []

    actionable_pairs = [(sym, sig) for sym, sig in signal_pairs if sig.signal in ("LONG", "SHORT")]
    correlations: dict[str, dict[str, float]] = {}
    if actionable_pairs and rest_client is not None:
        correlations = await compute_correlations(
            rest_client,
            redis_client=_safe_get_redis(),
        )

    for sym, sig in actionable_pairs:
        product = PRODUCT_REGISTRY.get(sym)
        if product is None:
            logger.warning("eligibility_missing_product", symbol=sym, mode=mode)
            continue

        candles = buffer.get_candles(sym, cfg.timeframe)
        if not candles:
            continue

        entry_price_usd = Decimal(str(candles[-1].close))
        sl_pct = DEFAULT_STARTUP_SL_PCT
        elig = check_instrument_eligibility(
            sym,
            sig,
            product,
            entry_price_usd,
            sl_pct,
            current_positions=positions,
        )
        if elig.reason_code is not None:
            continue

        funding_rate = (
            await rest_client.fetch_funding_rate(sym) if rest_client is not None else Decimal("0")
        )
        current_tp_pct = (
            sl_pct
            * Decimal(str(cfg.risk.atr_tp_multiplier))
            / Decimal(str(cfg.risk.atr_sl_multiplier))
        )
        funding_reason, adjusted_tp, _ = check_funding_rate(
            sym,
            funding_rate,
            Decimal(str(cfg.risk.expected_hold_hours)),
            current_tp_pct,
        )
        funding_adjusted = funding_reason is not None

        corr_reason, combined_risk, corr_detail = check_correlation_cap(
            sym,
            positions,
            correlations,
            new_signal_risk=Decimal(str(cfg.risk.risk_per_trade_pct)),
        )
        if corr_reason is not None:
            continue

        eligible_signals.append(
            EligibleSignal(
                original_signal=sig,
                product=product,
                lot_notional_inr=elig.lot_notional_inr,
                sl_amount_inr=elig.sl_amount_inr,
                reason_code=None,
                detail="eligible",
                funding_rate_8h=funding_rate,
                adjusted_tp_pct=adjusted_tp if funding_adjusted else None,
                funding_adjusted=funding_adjusted,
                correlation_risk_pct=combined_risk,
                correlation_detail=corr_detail,
            )
        )

    logger.info(
        "cycle_stage",
        stage="eligibility",
        mode=mode,
        eligible_count=len(eligible_signals),
        rejected_count=len(actionable_pairs) - len(eligible_signals),
    )
    return eligible_signals


async def _stage_sizing(
    mode: Mode,
    eligible_signals: list[EligibleSignal],
) -> list[PositionIntent]:
    """Compute Kelly + ATR contract sizes for eligible signals."""
    cfg = load_strategy_config(mode)
    buffer = get_default_buffer()
    intents: list[PositionIntent] = []

    for elig in eligible_signals:
        symbol = elig.product.symbol
        sig_side = elig.original_signal.signal
        if sig_side not in ("LONG", "SHORT"):
            continue
        side: Literal["LONG", "SHORT"] = "LONG" if sig_side == "LONG" else "SHORT"

        candles = buffer.get_candles(symbol, cfg.timeframe)
        if not candles:
            continue
        indicators = compute_indicators(candles)
        if indicators is None:
            continue

        atr_usd = Decimal(str(indicators["atr"]))
        entry_price_usd = Decimal(str(candles[-1].close))

        intent, reason, detail = compute_position_size(
            symbol=symbol,
            side=side,
            cfg=cfg,
            product=elig.product,
            entry_price_usd=entry_price_usd,
            atr_usd=atr_usd,
            equity_inr=DEFAULT_EQUITY_INR,
            funding_rate_8h=elig.funding_rate_8h,
        )
        if intent is not None:
            intents.append(intent)
        else:
            logger.info(
                "sizing_rejected",
                symbol=symbol,
                mode=mode,
                reason_code=reason.value if reason is not None else None,
                detail=detail,
            )

    logger.info(
        "cycle_stage",
        stage="sizing",
        mode=mode,
        intents_count=len(intents),
        rejected_count=len(eligible_signals) - len(intents),
    )
    return intents


_DD_HALT_REASONS: tuple[ReasonCode, ...] = (
    ReasonCode.DRAWDOWN_LIMIT_15PCT,
    ReasonCode.DAILY_LOSS_2PCT,
    ReasonCode.WEEKLY_LOSS_5PCT,
)


async def _stage_risk(
    mode: Mode,
    intents: list[PositionIntent],
) -> list[PositionIntent]:
    """Enforce kill-switch state and portfolio drawdown limits before advisory/execution."""
    try:
        await auto_resume_check()
    except Exception:
        logger.error("auto_resume_crashed", mode=mode, exc_info=True)

    state = await read_current_state()
    if state.state != KillSwitchState.NORMAL:
        logger.warning(
            "cycle_blocked_by_halt",
            mode=mode,
            state=state.state,
            halt_reason=state.halt_reason.value if state.halt_reason is not None else None,
        )
        logger.info(
            "cycle_stage",
            stage="risk",
            mode=mode,
            intents_count=0,
            blocked_by_halt=True,
        )
        return []

    if not intents:
        logger.info("risk_skipped_no_intents", mode=mode)
        logger.info("cycle_stage", stage="risk", mode=mode, intents_count=0)
        return []

    risk_state = await compute_portfolio_risk_state()
    if risk_state is None:
        logger.error("portfolio_risk_unavailable", mode=mode)
        logger.info(
            "cycle_stage",
            stage="risk",
            mode=mode,
            intents_count=0,
            portfolio_risk_failed=True,
        )
        return []

    verdict = check_portfolio_limits(risk_state)
    if not verdict.allowed:
        if verdict.reason_code in _DD_HALT_REASONS:
            try:
                await transition_to_halted_auto(verdict.reason_code)
                logger.warning(
                    "dd_halt_triggered",
                    mode=mode,
                    reason=verdict.reason_code.value,
                    detail=verdict.detail,
                )
            except InvalidTransitionError:
                logger.warning(
                    "concurrent_dd_halt_lost",
                    mode=mode,
                    reason=verdict.reason_code.value,
                )
            except Exception:
                logger.error("halt_transition_failed", mode=mode, exc_info=True)
        else:
            logger.warning(
                "portfolio_risk_blocked",
                mode=mode,
                reason=verdict.reason_code.value if verdict.reason_code else "unknown",
                detail=verdict.detail,
            )
        logger.info(
            "cycle_stage",
            stage="risk",
            mode=mode,
            intents_count=0,
            dd_breach=True,
            reason_code=verdict.reason_code.value if verdict.reason_code else None,
        )
        return []

    logger.info(
        "cycle_stage",
        stage="risk",
        mode=mode,
        intents_count=len(intents),
        portfolio_equity_inr=str(risk_state.current_equity_inr),
        cumulative_dd_pct=str(risk_state.cumulative_dd_pct),
    )
    return intents


_OLLAMA_MIN_BUDGET_SEC = 45.0
_OLLAMA_INTRADAY_NUM_PREDICT = 200
_OLLAMA_SWING_NUM_PREDICT = 600
_ENV_PLACEHOLDER = "REPLACE_ME"


def should_add_ollama(per_intent_timeout: float) -> bool:
    """Return True iff remaining per-intent budget >= 45s and OLLAMA_HOST is explicitly set."""
    if per_intent_timeout < _OLLAMA_MIN_BUDGET_SEC:
        return False
    ollama_host = os.environ.get("OLLAMA_HOST", "").strip()
    return bool(ollama_host and ollama_host != _ENV_PLACEHOLDER)


async def _stage_advisory(
    mode: Mode,
    intents: list[PositionIntent],
    *,
    aligned_classifications: Sequence[RegimeClassification] | None = None,
    structures: Sequence[StructureState] | None = None,
    eligible_signals: Sequence[EligibleSignal] | None = None,
    risk_state: PortfolioRiskState | None = None,
) -> list[Advisory]:
    """Route scalping -> template, intraday -> 1-node, swing -> 3-node via OpenRouter+Ollama."""
    if not intents:
        logger.info(
            "cycle_stage",
            stage="advisory",
            mode=mode,
            intents_count=0,
            advisories_count=0,
        )
        return []

    cfg = load_strategy_config(mode)

    resolved_risk = risk_state
    if resolved_risk is None:
        resolved_risk = await compute_portfolio_risk_state()

    per_intent_timeout = cfg.advisory.llm_budget_seconds / max(1, len(intents))
    use_llm = mode != "scalping"
    providers: list[LLMClient] = []

    if use_llm:
        openrouter_token = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if openrouter_token and openrouter_token != _ENV_PLACEHOLDER:
            try:
                providers.append(OpenRouterClient())
            except RuntimeError:
                logger.debug("openrouter_client_init_failed", mode=mode)

        if per_intent_timeout < _OLLAMA_MIN_BUDGET_SEC:
            logger.debug(
                "ollama_skipped_budget",
                mode=mode,
                per_intent_timeout=per_intent_timeout,
            )
        elif should_add_ollama(per_intent_timeout):
            num_predict = (
                _OLLAMA_INTRADAY_NUM_PREDICT if mode == "intraday" else _OLLAMA_SWING_NUM_PREDICT
            )
            providers.append(OllamaClient(num_predict=num_predict))
        else:
            logger.debug("ollama_not_configured", mode=mode)

        if not providers:
            logger.debug("openrouter_key_missing", mode=mode)
            use_llm = False

    chain = ChainedLLMClient(providers) if use_llm else None
    calls_per_intent = 1 if mode == "intraday" else 3

    regime_by_symbol = {c.symbol: c for c in (aligned_classifications or ())}
    structure_by_symbol = {s.symbol: s for s in (structures or ())}
    eligible_by_symbol = {e.product.symbol: e for e in (eligible_signals or ())}

    advisories: list[Advisory] = []
    try:
        for intent in intents:
            regime = regime_by_symbol.get(intent.symbol)
            structure = structure_by_symbol.get(intent.symbol)
            eligible = eligible_by_symbol.get(intent.symbol)

            advisory: Advisory | None = None
            if use_llm and chain is not None:
                allowed, detail = await check_and_increment_quota(calls=calls_per_intent)
                if not allowed:
                    if detail == "redis_unavailable":
                        logger.error(
                            "REDIS_UNAVAILABLE_quota",
                            mode=mode,
                            symbol=intent.symbol,
                        )
                    else:
                        logger.warning(
                            "LLM_QUOTA_EXCEEDED",
                            mode=mode,
                            symbol=intent.symbol,
                            reason=detail,
                        )
                else:
                    started = datetime.now(UTC)
                    try:
                        advisory = await asyncio.wait_for(
                            generate_llm_advisory(
                                intent=intent,
                                regime=regime,
                                structure=structure,
                                eligible=eligible,
                                risk_state=resolved_risk,
                                llm_client=chain,
                                mode=mode,
                            ),
                            timeout=per_intent_timeout,
                        )
                        duration_ms = int((datetime.now(UTC) - started).total_seconds() * 1000)
                        if advisory is not None:
                            await on_llm_success()
                            logger.info(
                                "llm_call",
                                provider=advisory.provider,
                                mode=mode,
                                symbol=intent.symbol,
                                prompt_version=advisory.prompt_version,
                                duration_ms=duration_ms,
                            )
                        else:
                            await on_llm_failure()
                            logger.warning(
                                "advisory_llm_fallback",
                                mode=mode,
                                symbol=intent.symbol,
                                provider="deterministic_template",
                                fallback_used=True,
                                duration_ms=duration_ms,
                            )
                    except TimeoutError:
                        duration_ms = int((datetime.now(UTC) - started).total_seconds() * 1000)
                        await on_llm_failure()
                        logger.warning(
                            "LLM_CYCLE_OVERRUN",
                            mode=mode,
                            symbol=intent.symbol,
                            budget_sec=cfg.advisory.llm_budget_seconds,
                            per_intent_timeout=per_intent_timeout,
                            duration_ms=duration_ms,
                        )
                        advisory = None
                    except Exception as exc:
                        duration_ms = int((datetime.now(UTC) - started).total_seconds() * 1000)
                        await on_llm_failure()
                        logger.warning(
                            "advisory_llm_fallback",
                            mode=mode,
                            symbol=intent.symbol,
                            error_type=type(exc).__name__,
                            provider="deterministic_template",
                            fallback_used=True,
                            duration_ms=duration_ms,
                        )
                        advisory = None

            if advisory is None:
                advisory = build_template_advisory(
                    intent=intent,
                    regime=regime,
                    structure=structure,
                    eligible=eligible,
                    risk_state=resolved_risk,
                )

            advisories.append(advisory)
            await save_advisory(advisory)
    finally:
        if chain is not None:
            try:
                await chain.aclose()
            except Exception:
                logger.warning("chain_aclose_failed", mode=mode, exc_info=True)

    logger.info(
        "cycle_stage",
        stage="advisory",
        mode=mode,
        intents_count=len(intents),
        advisories_count=len(advisories),
        llm_used=use_llm,
    )
    return advisories


async def _stage_execution(
    mode: Mode,
    intents: list[PositionIntent],
    *,
    cycle_ts: datetime | None = None,
    advisories: list[Advisory] | None = None,
) -> list[OrderResult]:
    """Submit approved intents as atomic Delta bracket orders and record OPEN trades."""
    if not intents:
        logger.info("cycle_stage", stage="execution", mode=mode, intents_count=0, orders_count=0)
        return []

    halt_snapshot = await read_current_state()
    if halt_snapshot.state != KillSwitchState.NORMAL:
        logger.warning(
            "execution_blocked_by_halt",
            mode=mode,
            state=halt_snapshot.state,
        )
        logger.info(
            "cycle_stage",
            stage="execution",
            mode=mode,
            intents_count=len(intents),
            orders_count=0,
        )
        return []

    delta_client = get_default_delta_client()
    if delta_client is None:
        logger.error("execution_client_missing", mode=mode)
        logger.info(
            "cycle_stage",
            stage="execution",
            mode=mode,
            intents_count=len(intents),
            orders_count=0,
        )
        return []

    advisory_by_symbol = {adv.symbol: adv for adv in (advisories or [])}
    resolved_ts = cycle_ts if cycle_ts is not None else datetime.now(UTC)
    results: list[OrderResult] = []

    for intent in intents:
        adv = advisory_by_symbol.get(intent.symbol)
        if adv is not None:
            logger.info(
                "pre_execution_advisory",
                symbol=intent.symbol,
                mode=mode,
                advisory_decision=adv.decision,
                advisory_provider=adv.provider,
            )

        coid = compute_client_order_id(intent.symbol, resolved_ts.isoformat(), intent.side)
        if await is_client_order_id_used(coid):
            logger.warning(
                "client_order_id_duplicate",
                symbol=intent.symbol,
                client_order_id=coid,
            )
            continue

        product = PRODUCT_REGISTRY.get(intent.symbol)
        if product is None:
            logger.error("product_missing", symbol=intent.symbol)
            continue

        try:
            result = await delta_client.place_bracket_order(intent, product, coid)
            await execute(
                _SQL_INSERT_TRADE,
                coid,
                intent.symbol,
                intent.mode,
                intent.side,
                intent.qty,
                intent.entry_price_usd,
                intent.sl_price_usd,
                intent.tp_price_usd,
                intent.leverage,
                str(result.broker_order_id),
                intent.config_version,
                result.submitted_at,
            )
            await record_order_success()
            logger.info(
                "order_submitted",
                symbol=intent.symbol,
                client_order_id=coid,
                broker_order_id=result.broker_order_id,
                qty=intent.qty,
            )
            results.append(result)
        except BracketExecutionError as exc:
            count = await record_order_failure()
            logger.error(
                "BRACKET_ORDER_FAILED",
                symbol=intent.symbol,
                client_order_id=coid,
                reason=exc.reason,
                http_status=exc.http_status,
                consecutive_errors=count,
            )
            if count >= KILL_API_ERRORS_THRESHOLD:
                break
        except Exception as exc:
            logger.error(
                "order_unexpected_error",
                symbol=intent.symbol,
                error_type=type(exc).__name__,
                exc_info=True,
            )

    logger.info(
        "cycle_stage",
        stage="execution",
        mode=mode,
        intents_count=len(intents),
        orders_count=len(results),
    )
    return results


async def run_cycle(mode: Mode) -> None:
    """Execute one fail-closed worker cycle for the given trading mode."""
    cycle_dt = datetime.now(UTC)
    cycle_ts = cycle_dt.isoformat()
    logger.info("cycle_start", mode=mode, cycle_ts=cycle_ts)

    try:
        try:
            await auto_resume_check()
        except Exception:
            logger.error("auto_resume_crashed", mode=mode, exc_info=True)

        logger.info("cycle_stage", stage="halt_check", mode=mode)
        row = await fetch_one(_SQL_HALT_CHECK, SYSTEM_STATE_SINGLETON_ID)
        if row is None:
            logger.warning(
                "cycle_aborted",
                mode=mode,
                outcome="ABORT",
                reason_code=ReasonCode.TRADING_HALTED,
                detail="system_state_missing",
            )
            return

        if bool(row["trading_halted"]):
            logger.info(
                "cycle_aborted",
                mode=mode,
                outcome="ABORT",
                reason_code=ReasonCode.TRADING_HALTED,
                halt_reason=row["halt_reason"],
            )
            return

        await _stage_data(mode)
        passed_symbols = await _stage_gate(mode)
        classifications = await _stage_regime(mode, passed_symbols)
        aligned = await _stage_mtf(mode, classifications)
        passed_structures = await _stage_structure(mode, aligned)
        signal_pairs = await _stage_strategy(mode, passed_structures, aligned)
        eligible = await _stage_eligibility(mode, signal_pairs, [])
        intents = await _stage_sizing(mode, eligible)
        approved = await _stage_risk(mode, intents)
        advisories = await _stage_advisory(
            mode,
            approved,
            aligned_classifications=aligned,
            structures=passed_structures,
            eligible_signals=eligible,
        )
        await _stage_execution(
            mode,
            approved,
            cycle_ts=cycle_dt,
            advisories=advisories,
        )

        logger.info("cycle_complete", mode=mode, outcome="COMPLETE")
    except GateBlockedError as exc:
        logger.warning(
            "cycle_aborted",
            mode=mode,
            outcome="ABORT",
            reason_code=exc.reason_code.value,
        )
        return
    except RegimeNoTradeError as exc:
        logger.warning(
            "cycle_aborted",
            mode=mode,
            outcome="ABORT",
            reason_code=exc.reason_code.value,
        )
        return
    except MTFConflictError as exc:
        logger.warning(
            "cycle_aborted",
            mode=mode,
            outcome="ABORT",
            reason_code=exc.reason_code.value,
            conflicts=exc.conflicts,
        )
        return
    except StructureNoConfluenceError as exc:
        logger.warning(
            "cycle_aborted",
            mode=mode,
            outcome="ABORT",
            reason_code=exc.reason_code.value,
            symbols=exc.symbols,
        )
        return
    except MacroBlackoutError as exc:
        logger.warning(
            "cycle_aborted",
            mode=mode,
            outcome="ABORT",
            reason_code=ReasonCode.MACRO_BLACKOUT.value,
            event_name=exc.event_name,
        )
        return
    except DataQualityError as exc:
        logger.warning(
            "cycle_aborted",
            mode=mode,
            outcome="ABORT",
            reason_code=exc.reason_code,
        )
        return
    except Exception as exc:
        logger.error(
            "cycle_error",
            mode=mode,
            outcome="ABORT",
            error_type=type(exc).__name__,
            exc_info=True,
        )
