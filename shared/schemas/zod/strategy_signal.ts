// Zod mirror of shared/schemas/strategy_signal.py (StrategySignal).
import { z } from "zod";
import { ReasonCodeZ, SignalSideZ, UtcDatetimeZ } from "./aliases.js";

export const StrategySignalSchema = z
  .object({
    signal: SignalSideZ,
    confidence: z.number().min(0).max(1),
    reason_code: ReasonCodeZ.nullable().default(null),
    strategy_mode: z.string().min(1).max(40),
    config_version: z.string().regex(/^v[0-9]+$/),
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
  });

export type StrategySignal = z.infer<typeof StrategySignalSchema>;
