// Zod mirror of shared/schemas/position.py (Position).
// Prices (entry_price, sl_price, tp_price) are Decimal strings in USDT;
// unrealized_pnl_inr is a signed Decimal string in INR.
import { z } from "zod";
import {
  ModeZ,
  PnlString,
  PriceString,
  QtyString,
  SignalSideZ,
  UtcDatetimeZ,
  compareDecimalStrings,
} from "./aliases.js";

export const PositionSchema = z
  .object({
    symbol: z.string().min(1).max(20),
    mode: ModeZ,
    side: SignalSideZ,
    qty: QtyString,
    entry_price: PriceString,
    sl_price: PriceString,
    tp_price: PriceString,
    liquidation_dist_pct: z.number().min(0).max(100),
    unrealized_pnl_inr: PnlString,
    config_version: z.string().regex(/^v[0-9]+$/),
    ts_utc: UtcDatetimeZ,
  })
  .strict()
  .superRefine((data, ctx) => {
    if (data.side !== "LONG" && data.side !== "SHORT") {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["side"],
        message: "position side must be LONG or SHORT",
      });
      return;
    }
    if (data.side === "LONG") {
      const validLong =
        compareDecimalStrings(data.sl_price, data.entry_price) < 0 &&
        compareDecimalStrings(data.entry_price, data.tp_price) < 0;
      if (!validLong) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["sl_price"],
          message: "LONG position requires sl_price < entry_price < tp_price",
        });
      }
    } else {
      const validShort =
        compareDecimalStrings(data.tp_price, data.entry_price) < 0 &&
        compareDecimalStrings(data.entry_price, data.sl_price) < 0;
      if (!validShort) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["tp_price"],
          message: "SHORT position requires tp_price < entry_price < sl_price",
        });
      }
    }
  });

export type Position = z.infer<typeof PositionSchema>;
