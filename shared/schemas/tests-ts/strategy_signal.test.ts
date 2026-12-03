import { describe, expect, it } from "vitest";
import { StrategySignalSchema } from "../zod/index.js";

const TS_UTC = "2026-12-03T04:00:00Z";

describe("StrategySignalSchema", () => {
  it("accepts LONG signal with free-form strategy_mode", () => {
    const sig = StrategySignalSchema.parse({
      signal: "LONG",
      confidence: 0.82,
      reason_code: null,
      strategy_mode: "breakout_v2",
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(sig.strategy_mode).toBe("breakout_v2");
  });

  it("rejects signal=NONE without reason_code", () => {
    const res = StrategySignalSchema.safeParse({
      signal: "NONE",
      confidence: 0.0,
      reason_code: null,
      strategy_mode: "breakout_v2",
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(res.success).toBe(false);
  });

  it("rejects extra fields on StrategySignal", () => {
    const res = StrategySignalSchema.safeParse({
      signal: "LONG",
      confidence: 0.8,
      reason_code: null,
      strategy_mode: "swing",
      config_version: "v1",
      ts_utc: TS_UTC,
      extra_field: "bad",
    });
    expect(res.success).toBe(false);
  });
});
