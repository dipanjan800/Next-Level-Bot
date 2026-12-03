"""Generate and drift-check Pydantic-to-Zod parity fixtures.

Deterministic offline script: validates every valid/invalid payload against
the 7 Pydantic v2 schemas and all 34 ReasonCode members, then emits or checks
shared/schemas/tests-ts/fixtures/parity.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shared.constants import ReasonCode  # noqa: E402
from shared.schemas import (  # noqa: E402
    Advisory,
    GateSnapshot,
    HaltState,
    Position,
    Regime,
    StrategySignal,
    StructureState,
)

FIXTURE_PATH = ROOT_DIR / "shared" / "schemas" / "tests-ts" / "fixtures" / "parity.json"
FIXED_TS_UTC = "2026-12-03T04:00:00Z"
EXPECTED_REASON_CODE_COUNT = 34

DRIFT_MESSAGE = (
    "PARITY_DRIFT: Pydantic schemas changed but fixtures not updated. "
    "Run `python scripts/gen_parity_fixtures.py` to regenerate, review the diff, "
    "and commit both together."
)

SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "GateSnapshot": GateSnapshot,
    "Regime": Regime,
    "StructureState": StructureState,
    "Position": Position,
    "Advisory": Advisory,
    "HaltState": HaltState,
    "StrategySignal": StrategySignal,
}


@dataclass(frozen=True)
class CaseSpec:
    """Single valid or invalid parity test case specification."""

    case_id: str
    schema: str
    valid: bool
    payload: dict[str, Any]


def _build_case_specs() -> list[CaseSpec]:
    return [
        # GateSnapshot (2 valid, 4 invalid incl. datetime edge cases)
        CaseSpec(
            case_id="gate_valid_pass",
            schema="GateSnapshot",
            valid=True,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "adx": 28.5,
                "choppiness": 38.2,
                "atr": 42.1,
                "rvol": 1.45,
                "bb_width": 0.032,
                "passed": True,
                "reason_code": None,
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="gate_valid_blocked",
            schema="GateSnapshot",
            valid=True,
            payload={
                "symbol": "ETHUSD",
                "mode": "scalping",
                "adx": 14.0,
                "choppiness": 64.0,
                "atr": 18.0,
                "rvol": 0.6,
                "bb_width": 0.011,
                "passed": False,
                "reason_code": ReasonCode.GATE_BLOCKED.value,
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="gate_invalid_fail_missing_reason",
            schema="GateSnapshot",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "adx": 15.0,
                "choppiness": 60.0,
                "atr": 20.0,
                "rvol": 0.8,
                "bb_width": 0.02,
                "passed": False,
                "reason_code": None,
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="gate_invalid_config_version",
            schema="GateSnapshot",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "adx": 28.5,
                "choppiness": 38.2,
                "atr": 42.1,
                "rvol": 1.45,
                "bb_width": 0.032,
                "passed": True,
                "reason_code": None,
                "config_version": "abc",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="gate_invalid_non_utc_offset",
            schema="GateSnapshot",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "adx": 28.5,
                "choppiness": 38.2,
                "atr": 42.1,
                "rvol": 1.45,
                "bb_width": 0.032,
                "passed": True,
                "reason_code": None,
                "config_version": "v1",
                "ts_utc": "2026-12-03T04:00:00+05:00",
            },
        ),
        CaseSpec(
            case_id="gate_invalid_naive_datetime",
            schema="GateSnapshot",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "adx": 28.5,
                "choppiness": 38.2,
                "atr": 42.1,
                "rvol": 1.45,
                "bb_width": 0.032,
                "passed": True,
                "reason_code": None,
                "config_version": "v1",
                "ts_utc": "2026-12-03T04:00:00",
            },
        ),
        # Regime (1 valid, 1 invalid)
        CaseSpec(
            case_id="regime_valid_trending",
            schema="Regime",
            valid=True,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "regime": "TRENDING",
                "adx_value": 29.4,
                "hysteresis_state": "TREND_ACTIVE",
                "upper_tf_regime": "TRENDING",
                "mtf_aligned": True,
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="regime_invalid_enum",
            schema="Regime",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "regime": "WRONG",
                "adx_value": 29.4,
                "hysteresis_state": "TREND_ACTIVE",
                "upper_tf_regime": None,
                "mtf_aligned": False,
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        # StructureState (1 valid, 2 invalid)
        CaseSpec(
            case_id="structure_valid_long",
            schema="StructureState",
            valid=True,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "signal": "LONG",
                "sweep_type": "bullish",
                "sweep_level": 2450.5,
                "ob_zone_high": 2480.0,
                "ob_zone_low": 2460.0,
                "confluence_score": 0.85,
                "reason_code": None,
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="structure_invalid_none_missing_reason",
            schema="StructureState",
            valid=False,
            payload={
                "symbol": "PAXGUSD",
                "mode": "swing",
                "signal": "NONE",
                "sweep_type": None,
                "sweep_level": None,
                "ob_zone_high": None,
                "ob_zone_low": None,
                "confluence_score": 0.2,
                "reason_code": None,
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="structure_invalid_ob_low_ge_high",
            schema="StructureState",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "signal": "LONG",
                "sweep_type": "bullish",
                "sweep_level": 2450.5,
                "ob_zone_high": 2460.0,
                "ob_zone_low": 2460.0,
                "confluence_score": 0.8,
                "reason_code": None,
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        # Position (3 valid, 5 invalid)
        CaseSpec(
            case_id="position_valid_long",
            schema="Position",
            valid=True,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "side": "LONG",
                "qty": "0.02000000",
                "entry_price": "2500.000000",
                "sl_price": "2450.000000",
                "tp_price": "2600.000000",
                "liquidation_dist_pct": 18.5,
                "unrealized_pnl_inr": "125.50",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="position_valid_short",
            schema="Position",
            valid=True,
            payload={
                "symbol": "PAXGUSD",
                "mode": "swing",
                "side": "SHORT",
                "qty": "0.01000000",
                "entry_price": "2650.000000",
                "sl_price": "2700.000000",
                "tp_price": "2550.000000",
                "liquidation_dist_pct": 22.0,
                "unrealized_pnl_inr": "0.00",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="position_valid_negative_pnl",
            schema="Position",
            valid=True,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "side": "LONG",
                "qty": "0.01000000",
                "entry_price": "2500.000000",
                "sl_price": "2450.000000",
                "tp_price": "2600.000000",
                "liquidation_dist_pct": 12.0,
                "unrealized_pnl_inr": "-180.75",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="position_invalid_side_none",
            schema="Position",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "side": "NONE",
                "qty": "0.01",
                "entry_price": "2500.00",
                "sl_price": "2450.00",
                "tp_price": "2600.00",
                "liquidation_dist_pct": 12.0,
                "unrealized_pnl_inr": "0.00",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="position_invalid_long_sl_ge_entry",
            schema="Position",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "side": "LONG",
                "qty": "0.01",
                "entry_price": "2500.00",
                "sl_price": "2500.00",
                "tp_price": "2600.00",
                "liquidation_dist_pct": 12.0,
                "unrealized_pnl_inr": "0.00",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="position_invalid_zero_entry_price",
            schema="Position",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "side": "LONG",
                "qty": "0.01",
                "entry_price": "0",
                "sl_price": "2450.00",
                "tp_price": "2600.00",
                "liquidation_dist_pct": 12.0,
                "unrealized_pnl_inr": "0.00",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="position_invalid_qty_9_decimals",
            schema="Position",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "side": "LONG",
                "qty": "0.000000001",
                "entry_price": "2500.00",
                "sl_price": "2450.00",
                "tp_price": "2600.00",
                "liquidation_dist_pct": 12.0,
                "unrealized_pnl_inr": "0.00",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="position_invalid_pnl_3_decimals",
            schema="Position",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "side": "LONG",
                "qty": "0.01",
                "entry_price": "2500.00",
                "sl_price": "2450.00",
                "tp_price": "2600.00",
                "liquidation_dist_pct": 12.0,
                "unrealized_pnl_inr": "-180.755",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        # Advisory (2 valid, 1 invalid)
        CaseSpec(
            case_id="advisory_valid_trade",
            schema="Advisory",
            valid=True,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "decision": "TRADE",
                "bull_view": "Sweep reclaimed with volume.",
                "bear_view": "Overhead supply near 2620.",
                "risk_note": "SL anchored below sweep wick.",
                "summary": "Long setup aligned with 1h trend.",
                "provider": "openrouter",
                "prompt_version": "p1",
                "fallback_used": False,
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="advisory_valid_veto",
            schema="Advisory",
            valid=True,
            payload={
                "symbol": "PAXGUSD",
                "mode": "swing",
                "decision": "VETO",
                "bull_view": None,
                "bear_view": "Spread widening ahead of macro print.",
                "risk_note": "Vetoed due to adverse risk-to-reward.",
                "summary": "Setup vetoed by risk review node.",
                "provider": "ollama",
                "prompt_version": "p2",
                "fallback_used": False,
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="advisory_invalid_fallback_provider",
            schema="Advisory",
            valid=False,
            payload={
                "symbol": "ETHUSD",
                "mode": "intraday",
                "decision": "NO_TRADE",
                "bull_view": None,
                "bear_view": None,
                "risk_note": None,
                "summary": "Advisory unavailable -- using deterministic fallback.",
                "provider": "openrouter",
                "prompt_version": "p1",
                "fallback_used": True,
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        # HaltState (3 valid, 1 invalid)
        CaseSpec(
            case_id="halt_valid_normal",
            schema="HaltState",
            valid=True,
            payload={
                "state": "NORMAL",
                "trading_halted": False,
                "halt_reason": None,
                "halt_triggered_at": None,
                "halt_cleared_at": FIXED_TS_UTC,
                "halt_cleared_by": "operator",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="halt_valid_auto",
            schema="HaltState",
            valid=True,
            payload={
                "state": "HALTED_AUTO",
                "trading_halted": True,
                "halt_reason": ReasonCode.KILL_API_ERRORS.value,
                "halt_triggered_at": FIXED_TS_UTC,
                "halt_cleared_at": None,
                "halt_cleared_by": None,
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="halt_valid_recovering",
            schema="HaltState",
            valid=True,
            payload={
                "state": "RECOVERING",
                "trading_halted": True,
                "halt_reason": ReasonCode.KILL_WS_DISCONNECT.value,
                "halt_triggered_at": FIXED_TS_UTC,
                "halt_cleared_at": None,
                "halt_cleared_by": None,
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="halt_invalid_normal_with_reason",
            schema="HaltState",
            valid=False,
            payload={
                "state": "NORMAL",
                "trading_halted": False,
                "halt_reason": ReasonCode.MANUAL_HALT.value,
                "halt_triggered_at": None,
                "halt_cleared_at": None,
                "halt_cleared_by": None,
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        # StrategySignal (2 valid, 1 invalid)
        CaseSpec(
            case_id="strategy_signal_valid_long",
            schema="StrategySignal",
            valid=True,
            payload={
                "signal": "LONG",
                "confidence": 0.82,
                "reason_code": None,
                "strategy_mode": "breakout_v2",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="strategy_signal_valid_none",
            schema="StrategySignal",
            valid=True,
            payload={
                "signal": "NONE",
                "confidence": 0.0,
                "reason_code": ReasonCode.ADVISORY_NO_TRADE.value,
                "strategy_mode": "swing",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
        CaseSpec(
            case_id="strategy_signal_invalid_none_missing_reason",
            schema="StrategySignal",
            valid=False,
            payload={
                "signal": "NONE",
                "confidence": 0.0,
                "reason_code": None,
                "strategy_mode": "breakout_v2",
                "config_version": "v1",
                "ts_utc": FIXED_TS_UTC,
            },
        ),
    ]


def build_parity_document() -> tuple[str, int, int]:
    """Validate all cases against Pydantic models and serialize deterministic JSON."""
    reason_codes = list(ReasonCode)
    if len(reason_codes) != EXPECTED_REASON_CODE_COUNT:
        raise RuntimeError(
            f"Expected {EXPECTED_REASON_CODE_COUNT} reason codes, found {len(reason_codes)}"
        )

    schema_cases: list[dict[str, Any]] = []
    for spec in _build_case_specs():
        model_cls = SCHEMA_MODELS[spec.schema]
        if spec.valid:
            instance = model_cls.model_validate(spec.payload)
            serialized_payload = json.loads(instance.model_dump_json())
            schema_cases.append(
                {
                    "id": spec.case_id,
                    "schema": spec.schema,
                    "valid": True,
                    "payload": serialized_payload,
                }
            )
        else:
            try:
                model_cls.model_validate(spec.payload)
            except ValidationError:
                pass
            else:
                raise RuntimeError(f"invalid fixture incorrectly accepted: {spec.case_id}")
            schema_cases.append(
                {
                    "id": spec.case_id,
                    "schema": spec.schema,
                    "valid": False,
                    "payload": spec.payload,
                }
            )

    reason_code_cases: list[dict[str, Any]] = [
        {"id": f"reason_valid_{str(code).lower()}", "code": str(code), "valid": True}
        for code in reason_codes
    ]
    reason_code_cases.append(
        {"id": "reason_invalid_unknown_code", "code": "UNKNOWN_CODE", "valid": False}
    )

    document = {
        "schema_cases": schema_cases,
        "reason_code_cases": reason_code_cases,
    }
    rendered = json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    return rendered, len(schema_cases), len(reason_codes)


def main() -> int:
    """CLI entry point for generating or drift-checking parity fixtures."""
    parser = argparse.ArgumentParser(description="Generate or verify Pydantic/Zod parity JSON.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify on-disk parity.json matches generated output without writing.",
    )
    args = parser.parse_args()

    rendered, schema_count, reason_count = build_parity_document()

    if args.check:
        if not FIXTURE_PATH.exists():
            print(DRIFT_MESSAGE, file=sys.stderr)
            return 1
        on_disk = FIXTURE_PATH.read_text(encoding="utf-8")
        if on_disk != rendered:
            print(DRIFT_MESSAGE, file=sys.stderr)
            return 1
        print(f"{schema_count} schema cases, {reason_count} reason codes, fixture in sync")
        return 0

    FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_PATH.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"{schema_count} schema cases, {reason_count} reason codes, fixture written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
