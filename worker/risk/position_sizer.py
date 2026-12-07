"""Deterministic Kelly + ATR contract-risk position sizer (all-Decimal arithmetic)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Literal

from shared.constants.reason_codes import ReasonCode
from shared.constants.risk_limits import (
    KELLY_FRACTION_MAX_DECIMAL,
    KELLY_WIN_PROB_DEFAULT,
    LEVERAGE_MAX_DECIMAL,
    MAX_SL_PCT,
    MIN_SL_PCT,
    RISK_PER_TRADE_PCT_MAX_DECIMAL,
    USDT_INR_RATE,
)
from shared.schemas.strategy_config import StrategyConfig
from worker.risk.funding import check_funding_rate
from worker.risk.models import PositionIntent, ProductInfo

__all__ = ["compute_position_size"]

_HALF = Decimal("0.5")
_ONE = Decimal("1")


def _round_away_from_entry_sl(
    raw_sl: Decimal, tick: Decimal, side: Literal["LONG", "SHORT"]
) -> Decimal:
    """Round SL away from entry conservatively (floor for LONG, ceiling for SHORT)."""
    rounding_mode = ROUND_FLOOR if side == "LONG" else ROUND_CEILING
    return (raw_sl / tick).to_integral_value(rounding=rounding_mode) * tick


def _round_nearest_tick(price: Decimal, tick: Decimal) -> Decimal:
    """Round price to nearest tick multiple."""
    return (price / tick).to_integral_value(rounding=ROUND_HALF_UP) * tick


def compute_position_size(
    symbol: str,
    side: Literal["LONG", "SHORT"],
    cfg: StrategyConfig,
    product: ProductInfo,
    entry_price_usd: Decimal,
    atr_usd: Decimal,
    equity_inr: Decimal,
    funding_rate_8h: Decimal | None = None,
) -> tuple[PositionIntent | None, ReasonCode | None, str]:
    """Compute contract-risk PositionIntent in pure Decimal math.

    Note: entry_price_usd is kept unrounded (latest close); only sl_price_usd and
    tp_price_usd are tick-rounded, and sl_distance_usd + actual_risk_inr are
    recomputed strictly AFTER tick rounding.
    """
    if entry_price_usd <= 0 or atr_usd <= 0 or equity_inr <= 0:
        return (None, ReasonCode.RISK_LIMIT_EXCEEDED, "entry, atr, and equity must be > 0")

    sl_mult = Decimal(str(cfg.risk.atr_sl_multiplier))
    tp_mult = Decimal(str(cfg.risk.atr_tp_multiplier))
    sl_distance_raw = atr_usd * sl_mult
    tp_distance_raw = atr_usd * tp_mult

    if side == "LONG":
        raw_sl = entry_price_usd - sl_distance_raw
        raw_tp = entry_price_usd + tp_distance_raw
    else:
        raw_sl = entry_price_usd + sl_distance_raw
        raw_tp = entry_price_usd - tp_distance_raw

    if raw_sl <= 0 or raw_tp <= 0:
        return (None, ReasonCode.RISK_LIMIT_EXCEEDED, "raw sl/tp <= 0")

    sl_pct_raw = sl_distance_raw / entry_price_usd
    if sl_pct_raw < MIN_SL_PCT:
        return (None, ReasonCode.RISK_LIMIT_EXCEEDED, f"sl_pct {sl_pct_raw} < {MIN_SL_PCT}")
    if sl_pct_raw > MAX_SL_PCT:
        return (None, ReasonCode.RISK_LIMIT_EXCEEDED, f"sl_pct {sl_pct_raw} > {MAX_SL_PCT}")

    tick = product.tick_size
    rounded_sl = _round_away_from_entry_sl(raw_sl, tick, side)
    rounded_tp = _round_nearest_tick(raw_tp, tick)

    if side == "LONG" and not (rounded_sl < entry_price_usd < rounded_tp):
        return (None, ReasonCode.RISK_LIMIT_EXCEEDED, "post-tick bracket invalid")
    if side == "SHORT" and not (rounded_tp < entry_price_usd < rounded_sl):
        return (None, ReasonCode.RISK_LIMIT_EXCEEDED, "post-tick bracket invalid")

    sl_distance_usd = abs(entry_price_usd - rounded_sl)
    tp_distance_usd = abs(rounded_tp - entry_price_usd)
    sl_pct = sl_distance_usd / entry_price_usd
    tp_pct = tp_distance_usd / entry_price_usd

    if funding_rate_8h is not None:
        _, adjusted_tp_pct, _ = check_funding_rate(
            symbol,
            funding_rate_8h,
            Decimal(str(cfg.risk.expected_hold_hours)),
            tp_pct,
        )
        if adjusted_tp_pct != tp_pct:
            raw_adj_tp = (
                entry_price_usd * (_ONE + adjusted_tp_pct)
                if side == "LONG"
                else entry_price_usd * (_ONE - adjusted_tp_pct)
            )
            if raw_adj_tp <= 0:
                return (None, ReasonCode.RISK_LIMIT_EXCEEDED, "adjusted tp <= 0")
            rounded_tp = _round_nearest_tick(raw_adj_tp, tick)
            if side == "LONG" and not (rounded_sl < entry_price_usd < rounded_tp):
                return (None, ReasonCode.RISK_LIMIT_EXCEEDED, "post-funding bracket invalid")
            if side == "SHORT" and not (rounded_tp < entry_price_usd < rounded_sl):
                return (None, ReasonCode.RISK_LIMIT_EXCEEDED, "post-funding bracket invalid")
            tp_distance_usd = abs(rounded_tp - entry_price_usd)
            tp_pct = tp_distance_usd / entry_price_usd

    p = KELLY_WIN_PROB_DEFAULT
    b = tp_mult / sl_mult
    f_star = (p * b - (_ONE - p)) / b
    if f_star <= 0:
        return (
            None,
            ReasonCode.RISK_LIMIT_EXCEEDED,
            f"f*={f_star} <= 0 (negative expectancy)",
        )
    f_half = f_star * _HALF
    kelly_yaml = Decimal(str(cfg.risk.kelly_fraction))
    effective_kelly = min(f_half, kelly_yaml, KELLY_FRACTION_MAX_DECIMAL)

    yaml_risk_pct = Decimal(str(cfg.risk.risk_per_trade_pct))
    effective_risk_pct = min(yaml_risk_pct, RISK_PER_TRADE_PCT_MAX_DECIMAL)
    effective_risk_budget = min(equity_inr * effective_risk_pct, equity_inr * effective_kelly)

    per_contract_risk_inr = product.contract_value * sl_distance_usd * USDT_INR_RATE
    if per_contract_risk_inr <= 0:
        return (None, ReasonCode.RISK_LIMIT_EXCEEDED, "per_contract_risk<=0")

    raw_qty = effective_risk_budget / per_contract_risk_inr
    min_size = Decimal(product.min_trade_size)
    qty_int = int((raw_qty / min_size).to_integral_value(rounding=ROUND_FLOOR) * min_size)
    if qty_int == 0:
        return (
            None,
            ReasonCode.LOT_TOO_LARGE,
            (
                f"qty rounded to 0 (per_contract_risk={per_contract_risk_inr} "
                f"> budget={effective_risk_budget})"
            ),
        )

    per_contract_notional_inr = product.contract_value * entry_price_usd * USDT_INR_RATE
    actual_notional_inr = Decimal(qty_int) * per_contract_notional_inr
    actual_leverage = actual_notional_inr / equity_inr

    lev_max = min(Decimal(str(cfg.risk.leverage_max)), LEVERAGE_MAX_DECIMAL)
    if actual_leverage > lev_max:
        max_notional_inr = equity_inr * lev_max
        max_raw_qty = max_notional_inr / per_contract_notional_inr
        max_qty_int = int(
            (max_raw_qty / min_size).to_integral_value(rounding=ROUND_FLOOR) * min_size
        )
        qty_int = min(qty_int, max_qty_int)
        if qty_int == 0:
            return (None, ReasonCode.LOT_TOO_LARGE, "qty=0 after leverage cap")
        actual_notional_inr = Decimal(qty_int) * per_contract_notional_inr
        actual_leverage = actual_notional_inr / equity_inr

    actual_risk_inr = Decimal(qty_int) * product.contract_value * sl_distance_usd * USDT_INR_RATE
    if actual_risk_inr > effective_risk_budget:
        return (
            None,
            ReasonCode.RISK_LIMIT_EXCEEDED,
            f"actual_risk {actual_risk_inr} > budget {effective_risk_budget}",
        )

    return (
        PositionIntent(
            symbol=symbol,
            mode=cfg.mode,
            side=side,
            qty=qty_int,
            entry_price_usd=entry_price_usd,
            sl_price_usd=rounded_sl,
            tp_price_usd=rounded_tp,
            sl_distance_pct=sl_pct,
            tp_distance_pct=tp_pct,
            position_notional_inr=actual_notional_inr,
            risk_amount_inr=actual_risk_inr,
            leverage=actual_leverage,
            kelly_fraction_used=effective_kelly,
            config_version=cfg.config_version,
            ts_utc=datetime.now(UTC),
        ),
        None,
        "ok",
    )
