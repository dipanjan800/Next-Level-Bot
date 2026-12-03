import { describe, expect, it } from "vitest";
import { PositionSchema } from "../zod/index.js";

const TS_UTC = "2026-12-03T04:00:00Z";

describe("PositionSchema", () => {
  it("accepts valid LONG position", () => {
    const pos = PositionSchema.parse({
      symbol: "ETHUSD",
      mode: "intraday",
      side: "LONG",
      qty: "0.02000000",
      entry_price: "2500.000000",
      sl_price: "2450.000000",
      tp_price: "2600.000000",
      liquidation_dist_pct: 18.5,
      unrealized_pnl_inr: "125.50",
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(pos.side).toBe("LONG");
  });

  it("accepts valid SHORT position", () => {
    const pos = PositionSchema.parse({
      symbol: "PAXGUSD",
      mode: "swing",
      side: "SHORT",
      qty: "0.01",
      entry_price: "2650.00",
      sl_price: "2700.00",
      tp_price: "2550.00",
      liquidation_dist_pct: 22.0,
      unrealized_pnl_inr: "0.00",
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(pos.side).toBe("SHORT");
  });

  it("test_position_negative_pnl_accepted", () => {
    const pos = PositionSchema.parse({
      symbol: "ETHUSD",
      mode: "intraday",
      side: "LONG",
      qty: "0.01",
      entry_price: "2500.00",
      sl_price: "2450.00",
      tp_price: "2600.00",
      liquidation_dist_pct: 12.0,
      unrealized_pnl_inr: "-180.75",
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(pos.unrealized_pnl_inr).toBe("-180.75");
  });

  it("test_position_rejects_zero_qty", () => {
    const res = PositionSchema.safeParse({
      symbol: "ETHUSD",
      mode: "intraday",
      side: "LONG",
      qty: "0.00000000",
      entry_price: "2500.00",
      sl_price: "2450.00",
      tp_price: "2600.00",
      liquidation_dist_pct: 12.0,
      unrealized_pnl_inr: "0.00",
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(res.success).toBe(false);
  });

  it("test_position_rejects_qty_9_decimals", () => {
    const res = PositionSchema.safeParse({
      symbol: "ETHUSD",
      mode: "intraday",
      side: "LONG",
      qty: "0.000000001",
      entry_price: "2500.00",
      sl_price: "2450.00",
      tp_price: "2600.00",
      liquidation_dist_pct: 12.0,
      unrealized_pnl_inr: "0.00",
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(res.success).toBe(false);
  });

  it("rejects LONG when sl_price >= entry_price", () => {
    const res = PositionSchema.safeParse({
      symbol: "ETHUSD",
      mode: "intraday",
      side: "LONG",
      qty: "0.01",
      entry_price: "2500.00",
      sl_price: "2500.00",
      tp_price: "2600.00",
      liquidation_dist_pct: 12.0,
      unrealized_pnl_inr: "0.00",
      config_version: "v1",
      ts_utc: TS_UTC,
    });
    expect(res.success).toBe(false);
  });

  it("test_position_rejects_extra_field", () => {
    const res = PositionSchema.safeParse({
      symbol: "ETHUSD",
      mode: "intraday",
      side: "LONG",
      qty: "0.01",
      entry_price: "2500.00",
      sl_price: "2450.00",
      tp_price: "2600.00",
      liquidation_dist_pct: 12.0,
      unrealized_pnl_inr: "10.00",
      config_version: "v1",
      ts_utc: TS_UTC,
      extra_field: "bad",
    });
    expect(res.success).toBe(false);
  });
});
