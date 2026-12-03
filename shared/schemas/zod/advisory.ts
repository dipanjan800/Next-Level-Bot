// Zod mirror of shared/schemas/advisory.py (Advisory).
import { z } from "zod";
import { AdvisoryDecisionZ, LLMProviderZ, ModeZ, UtcDatetimeZ } from "./aliases.js";

export const AdvisorySchema = z
  .object({
    symbol: z.string().min(1).max(20),
    mode: ModeZ,
    decision: AdvisoryDecisionZ,
    bull_view: z.string().max(2000).nullable().default(null),
    bear_view: z.string().max(2000).nullable().default(null),
    risk_note: z.string().max(2000).nullable().default(null),
    summary: z.string().min(1).max(4000),
    provider: LLMProviderZ,
    prompt_version: z.string().regex(/^p[0-9]+$/),
    fallback_used: z.boolean(),
    config_version: z.string().regex(/^v[0-9]+$/),
    ts_utc: UtcDatetimeZ,
  })
  .strict()
  .superRefine((data, ctx) => {
    if (data.fallback_used && data.provider !== "deterministic_template") {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["provider"],
        message: "provider must be 'deterministic_template' when fallback_used is True",
      });
    }
    if (data.decision === "VETO" && (!data.risk_note || data.risk_note.length === 0)) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["risk_note"],
        message: "risk_note required when decision is VETO",
      });
    }
  });

export type Advisory = z.infer<typeof AdvisorySchema>;
