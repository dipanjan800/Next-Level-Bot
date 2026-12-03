// Zod mirror of shared/schemas/gate.py (GateSnapshot).
import { z } from "zod";
import { ModeZ, ReasonCodeZ, UtcDatetimeZ } from "./aliases.js";

export const GateSnapshotSchema = z
  .object({
    symbol: z.string().min(1).max(20),
    mode: ModeZ,
    adx: z.number().min(0).max(100),
    choppiness: z.number().min(0).max(100),
    atr: z.number().min(0),
    rvol: z.number().min(0),
    bb_width: z.number().min(0),
    passed: z.boolean(),
    reason_code: ReasonCodeZ.nullable().default(null),
    config_version: z.string().regex(/^v[0-9]+$/),
    ts_utc: UtcDatetimeZ,
  })
  .strict()
  .superRefine((data, ctx) => {
    if (!data.passed && data.reason_code === null) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["reason_code"],
        message: "reason_code required when passed is False",
      });
    }
  });

export type GateSnapshot = z.infer<typeof GateSnapshotSchema>;
