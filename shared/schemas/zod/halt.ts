// Zod mirror of shared/schemas/halt.py (HaltState).
import { z } from "zod";
import { HaltStateNameZ, ReasonCodeZ, UtcDatetimeZ } from "./aliases.js";

export const HaltStateSchema = z
  .object({
    state: HaltStateNameZ,
    trading_halted: z.boolean(),
    halt_reason: ReasonCodeZ.nullable().default(null),
    halt_triggered_at: UtcDatetimeZ.nullable().default(null),
    halt_cleared_at: UtcDatetimeZ.nullable().default(null),
    halt_cleared_by: z.string().max(100).nullable().default(null),
    ts_utc: UtcDatetimeZ,
  })
  .strict()
  .superRefine((data, ctx) => {
    if (data.state === "NORMAL") {
      if (data.trading_halted) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["trading_halted"],
          message: "trading_halted must be False when state is NORMAL",
        });
      }
      if (data.halt_reason !== null) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["halt_reason"],
          message: "halt_reason must be None when state is NORMAL",
        });
      }
    } else if (data.state === "HALTED_AUTO" || data.state === "HALTED_MANUAL") {
      if (!data.trading_halted) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["trading_halted"],
          message: "trading_halted must be True when state is halted",
        });
      }
      if (data.halt_reason === null) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["halt_reason"],
          message: "halt_reason required when state is halted",
        });
      }
      if (data.halt_triggered_at === null) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["halt_triggered_at"],
          message: "halt_triggered_at required when state is halted",
        });
      }
    } else if (data.state === "RECOVERING") {
      if (!data.trading_halted) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["trading_halted"],
          message: "trading_halted must remain True during RECOVERING",
        });
      }
      if (data.halt_reason === null) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["halt_reason"],
          message: "halt_reason required during RECOVERING",
        });
      }
    }

    if (
      data.halt_cleared_at !== null &&
      (!data.halt_cleared_by || data.halt_cleared_by.length === 0)
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["halt_cleared_by"],
        message: "halt_cleared_by required when halt_cleared_at is set",
      });
    }
  });

export type HaltState = z.infer<typeof HaltStateSchema>;
