import { describe, expect, it } from "vitest";
import { HaltStateSchema } from "../zod/index.js";

const TS_UTC = "2026-12-03T04:00:00Z";

describe("HaltStateSchema", () => {
  it("accepts NORMAL with trading_halted=false and halt_reason=null", () => {
    const state = HaltStateSchema.parse({
      state: "NORMAL",
      trading_halted: false,
      halt_reason: null,
      halt_triggered_at: null,
      halt_cleared_at: TS_UTC,
      halt_cleared_by: "operator",
      ts_utc: TS_UTC,
    });
    expect(state.trading_halted).toBe(false);
  });

  it("enforces trading_halted=true during RECOVERING", () => {
    expect(
      HaltStateSchema.safeParse({
        state: "RECOVERING",
        trading_halted: true,
        halt_reason: "KILL_WS_DISCONNECT",
        halt_triggered_at: TS_UTC,
        ts_utc: TS_UTC,
      }).success,
    ).toBe(true);

    expect(
      HaltStateSchema.safeParse({
        state: "RECOVERING",
        trading_halted: false,
        halt_reason: "KILL_WS_DISCONNECT",
        halt_triggered_at: TS_UTC,
        ts_utc: TS_UTC,
      }).success,
    ).toBe(false);
  });

  it("rejects extra fields on HaltState", () => {
    const res = HaltStateSchema.safeParse({
      state: "NORMAL",
      trading_halted: false,
      halt_reason: null,
      ts_utc: TS_UTC,
      extra_field: true,
    });
    expect(res.success).toBe(false);
  });
});
