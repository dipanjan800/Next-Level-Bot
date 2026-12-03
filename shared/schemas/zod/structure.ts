// Zod mirror of shared/schemas/structure.py (StructureState).
import { z } from "zod";
import { ModeZ, ReasonCodeZ, SignalSideZ, UtcDatetimeZ } from "./aliases.js";

export const StructureStateSchema = z
  .object({
    symbol: z.string().min(1).max(20),
    mode: ModeZ,
    signal: SignalSideZ,
    sweep_type: z.enum(["bullish", "bearish"]).nullable().default(null),
    sweep_level: z.number().min(0).nullable().default(null),
    ob_zone_high: z.number().min(0).nullable().default(null),
    ob_zone_low: z.number().min(0).nullable().default(null),
    confluence_score: z.number().min(0).max(1),
    reason_code: ReasonCodeZ.nullable().default(null),
    ts_utc: UtcDatetimeZ,
  })
  .strict()
  .superRefine((data, ctx) => {
    if (data.signal === "NONE" && data.reason_code === null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["reason_code"],
        message: "reason_code required when signal is NONE",
      });
    }
    if (data.signal === "LONG" || data.signal === "SHORT") {
      if (data.ob_zone_high === null || data.ob_zone_low === null) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["ob_zone_low"],
          message: "ob_zone_high and ob_zone_low required for LONG/SHORT signal",
        });
      } else if (data.ob_zone_low >= data.ob_zone_high) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["ob_zone_low"],
          message: "ob_zone_low must be strictly less than ob_zone_high",
        });
      }
    }
  });

export type StructureState = z.infer<typeof StructureStateSchema>;
