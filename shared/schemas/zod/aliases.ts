// Mirror of shared/schemas/aliases.py and shared/constants/reason_codes.ts.
// Parity enforced by test in Task 1.3b.

import { z } from "zod";
import { ReasonCode } from "../../constants/reason_codes.js";

const reasonCodeValues = Object.values(ReasonCode) as [ReasonCode, ...ReasonCode[]];

export const ReasonCodeZ = z.enum(reasonCodeValues);
export const ModeZ = z.enum(["scalping", "intraday", "swing"]);
export const RegimeTypeZ = z.enum([
  "TRENDING",
  "RANGING",
  "HIGH_VOLATILITY",
  "NO_TRADE_ZONE",
]);
export const SignalSideZ = z.enum(["LONG", "SHORT", "NONE"]);
export const HaltStateNameZ = z.enum([
  "NORMAL",
  "HALTED_AUTO",
  "HALTED_MANUAL",
  "RECOVERING",
]);
export const AdvisoryDecisionZ = z.enum(["TRADE", "NO_TRADE", "VETO"]);
export const LLMProviderZ = z.enum([
  "openrouter",
  "ollama",
  "deterministic_template",
]);

export const UtcDatetimeZ = z.string().datetime({
  message: "datetime must be timezone-aware UTC (ISO 8601 Z)",
});

const decimalPlaces = (v: string): number => {
  const [, frac] = v.split(".");
  return frac?.length ?? 0;
};

/** Decimal string (> 0, <= 8 decimal places) matching Pydantic Decimal JSON serialization. */
export const QtyString = z
  .string()
  .regex(/^\d+(\.\d+)?$/, "qty must be a positive decimal string")
  .refine((v) => Number(v) > 0, "qty must be > 0")
  .refine((v) => decimalPlaces(v) <= 8, "qty supports at most 8 decimal places");

/** Decimal price string in USDT (> 0, <= 6 decimal places) matching Pydantic Decimal JSON. */
export const PriceString = z
  .string()
  .regex(/^\d+(\.\d+)?$/, "price must be a positive decimal string")
  .refine((v) => Number(v) > 0, "price must be > 0")
  .refine((v) => decimalPlaces(v) <= 6, "price supports at most 6 decimal places");

/** Signed Decimal PnL string in INR (<= 2 decimal places) matching Pydantic Decimal JSON. */
export const PnlString = z
  .string()
  .regex(/^-?\d+(\.\d+)?$/, "unrealized_pnl_inr must be a valid decimal string")
  .refine((v) => decimalPlaces(v) <= 2, "unrealized_pnl_inr supports at most 2 decimal places");

/** Exact decimal string comparison without IEEE-754 float precision loss. */
export function compareDecimalStrings(a: string, b: string): number {
  const [aInt = "0", aFrac = ""] = a.split(".");
  const [bInt = "0", bFrac = ""] = b.split(".");
  const scale = Math.max(aFrac.length, bFrac.length);
  const aScaled = BigInt(aInt + aFrac.padEnd(scale, "0"));
  const bScaled = BigInt(bInt + bFrac.padEnd(scale, "0"));
  if (aScaled < bScaled) return -1;
  if (aScaled > bScaled) return 1;
  return 0;
}
