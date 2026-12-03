import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { z } from "zod";
import {
  AdvisorySchema,
  GateSnapshotSchema,
  HaltStateSchema,
  PositionSchema,
  ReasonCodeZ,
  RegimeSchema,
  StrategySignalSchema,
  StructureStateSchema,
} from "../zod/index.js";

const currentDir = dirname(fileURLToPath(import.meta.url));
const fixturePath = join(currentDir, "fixtures", "parity.json");

const SCHEMA_MAP = {
  GateSnapshot: GateSnapshotSchema,
  Regime: RegimeSchema,
  StructureState: StructureStateSchema,
  Position: PositionSchema,
  Advisory: AdvisorySchema,
  HaltState: HaltStateSchema,
  StrategySignal: StrategySignalSchema,
} as const;

type SchemaName = keyof typeof SCHEMA_MAP;

interface SchemaCase {
  id: string;
  schema: SchemaName;
  valid: boolean;
  payload: unknown;
}

interface ReasonCodeCase {
  id: string;
  code: string;
  valid: boolean;
}

interface ParityFixture {
  schema_cases: SchemaCase[];
  reason_code_cases: ReasonCodeCase[];
}

const rawFixture = JSON.parse(readFileSync(fixturePath, "utf-8")) as ParityFixture;

describe("Pydantic <-> Zod parity (schemas)", () => {
  it("contains 29 schema cases (14 valid + 15 invalid)", () => {
    expect(rawFixture.schema_cases).toHaveLength(29);
    expect(rawFixture.schema_cases.filter((c) => c.valid)).toHaveLength(14);
    expect(rawFixture.schema_cases.filter((c) => !c.valid)).toHaveLength(15);
  });

  for (const entry of rawFixture.schema_cases) {
    it(`[${entry.schema}] ${entry.id} (expected valid=${String(entry.valid)})`, () => {
      const schema: z.ZodTypeAny = SCHEMA_MAP[entry.schema];
      const result = schema.safeParse(entry.payload);
      expect(result.success).toBe(entry.valid);
    });
  }
});

describe("Pydantic <-> Zod parity (ReasonCode)", () => {
  it("contains 35 reason code assertions (34 valid + 1 invalid)", () => {
    expect(rawFixture.reason_code_cases).toHaveLength(35);
  });

  for (const entry of rawFixture.reason_code_cases) {
    it(`[ReasonCode] ${entry.id} (expected valid=${String(entry.valid)})`, () => {
      const result = ReasonCodeZ.safeParse(entry.code);
      expect(result.success).toBe(entry.valid);
    });
  }
});
