// Zod mirror of shared/schemas/regime.py (Regime).
import { z } from "zod";
import { ModeZ, RegimeTypeZ, UtcDatetimeZ } from "./aliases.js";

export const RegimeSchema = z
  .object({
    symbol: z.string().min(1).max(20),
    mode: ModeZ,
    regime: RegimeTypeZ,
    adx_value: z.number().min(0).max(100),
    hysteresis_state: z.string().min(1).max(40),
    upper_tf_regime: RegimeTypeZ.nullable().default(null),
    mtf_aligned: z.boolean(),
    ts_utc: UtcDatetimeZ,
  })
  .strict();

export type Regime = z.infer<typeof RegimeSchema>;
