import { describe, expect, it } from "vitest";
import {
  GateSnapshotSchema,
  RegimeSchema,
  StructureStateSchema,
} from "../zod/index.js";

const TS_UTC = "2026-12-03T04:00:00Z";

describe("GateSnapshotSchema (and market snapshots)", () => {
  it("accepts valid PASS gate snapshot", () => {
    const parsed = GateSnapshotSchema.parse({
      symbol: "ETHUSD",
      mode: "intraday",
      adx: 28.5,
      choppiness: 38.2,
      atr: 42.1,
      rvol: 1.45,
      bb_width: 0.032,
      passed: true,
      reason_code: null,
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(parsed.passed).toBe(true);
    expect(parsed.reason_code).toBeNull();
  });

  it("rejects passed=false without reason_code", () => {
    const result = GateSnapshotSchema.safeParse({
      symbol: "ETHUSD",
      mode: "scalping",
      adx: 14.0,
      choppiness: 64.0,
      atr: 18.0,
      rvol: 0.6,
      bb_width: 0.011,
      passed: false,
      reason_code: null,
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(result.success).toBe(false);
  });

  it("rejects non-UTC or naive datetime strings", () => {
    expect(
      GateSnapshotSchema.safeParse({
        symbol: "ETHUSD",
        mode: "intraday",
        adx: 27.0,
        choppiness: 42.0,
        atr: 35.0,
        rvol: 1.1,
        bb_width: 0.03,
        passed: true,
        reason_code: null,
        config_version: "v1",
        ts_utc: "2026-12-03T04:00:00",
      }).success,
    ).toBe(false);

    expect(
      GateSnapshotSchema.safeParse({
        symbol: "ETHUSD",
        mode: "intraday",
        adx: 27.0,
        choppiness: 42.0,
        atr: 35.0,
        rvol: 1.1,
        bb_width: 0.03,
        passed: true,
        reason_code: null,
        config_version: "v1",
        ts_utc: "2026-12-03T09:30:00+05:30",
      }).success,
    ).toBe(false);
  });

  it("rejects extra fields on GateSnapshot, Regime, and StructureState", () => {
    expect(
      GateSnapshotSchema.safeParse({
        symbol: "ETHUSD",
        mode: "swing",
        adx: 30,
        choppiness: 40,
        atr: 50,
        rvol: 1.2,
        bb_width: 0.04,
        passed: true,
        reason_code: null,
        config_version: "v1",
        ts_utc: TS_UTC,
        extra: 1,
      }).success,
    ).toBe(false);

    expect(
      RegimeSchema.safeParse({
        symbol: "ETHUSD",
        mode: "intraday",
        regime: "TRENDING",
        adx_value: 29.4,
        hysteresis_state: "TREND_ACTIVE",
        upper_tf_regime: "TRENDING",
        mtf_aligned: true,
        ts_utc: TS_UTC,
        extra: 1,
      }).success,
    ).toBe(false);

    expect(
      StructureStateSchema.safeParse({
        symbol: "ETHUSD",
        mode: "intraday",
        signal: "LONG",
        sweep_type: "bullish",
        sweep_level: 2450.5,
        ob_zone_high: 2480.0,
        ob_zone_low: 2460.0,
        confluence_score: 0.85,
        reason_code: null,
        ts_utc: TS_UTC,
        extra: 1,
      }).success,
    ).toBe(false);
  });
});
