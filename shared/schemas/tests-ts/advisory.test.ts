import { describe, expect, it } from "vitest";
import { AdvisorySchema } from "../zod/index.js";

const TS_UTC = "2026-12-03T04:00:00Z";

describe("AdvisorySchema", () => {
  it("accepts valid TRADE advisory", () => {
    const adv = AdvisorySchema.parse({
      symbol: "ETHUSD",
      mode: "intraday",
      decision: "TRADE",
      bull_view: "Sweep reclaimed with volume.",
      bear_view: "Overhead supply near 2620.",
      risk_note: "SL anchored below sweep wick.",
      summary: "Long setup aligned with 1h trend.",
      provider: "openrouter",
      prompt_version: "p1",
      fallback_used: false,
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(adv.decision).toBe("TRADE");
  });

  it("rejects fallback_used=true with non-template provider", () => {
    const res = AdvisorySchema.safeParse({
      symbol: "ETHUSD",
      mode: "intraday",
      decision: "NO_TRADE",
      summary: "Advisory unavailable -- using deterministic fallback.",
      provider: "openrouter",
      prompt_version: "p1",
      fallback_used: true,
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(res.success).toBe(false);
  });

  it("rejects VETO without risk_note and rejects extra fields", () => {
    expect(
      AdvisorySchema.safeParse({
        symbol: "PAXGUSD",
        mode: "swing",
        decision: "VETO",
        risk_note: null,
        summary: "Vetoed by risk review node.",
        provider: "ollama",
        prompt_version: "p2",
        fallback_used: false,
        config_version: "v1",
        ts_utc: TS_UTC,
      }).success,
    ).toBe(false);

    expect(
      AdvisorySchema.safeParse({
        symbol: "ETHUSD",
        mode: "intraday",
        decision: "TRADE",
        summary: "Valid trade summary.",
        provider: "openrouter",
        prompt_version: "p1",
        fallback_used: false,
        config_version: "v1",
        ts_utc: TS_UTC,
        extra_field: 1,
      }).success,
    ).toBe(false);
  });
});
