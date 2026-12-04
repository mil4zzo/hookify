import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { buildComputeFixtureText, COMPUTE_FIXTURE_PATH } from "../../../scripts/generate-lead-economics-compute-fixture";

/**
 * Paridade da CONTA da economia do lead (CPL Max, CPL Real, Margem, Leads com nota):
 * contrato TS × espelho Python (`backend/app/services/lead_economics.py`). O irmão
 * Python é `backend/tests/test_lead_economics_compute.py`, sobre a MESMA fixture.
 */
const FIXTURE = join(__dirname, "fixtures", "lead_economics_compute_cases.json");

test("fixture da conta = o que o contrato calcula hoje", () => {
  assert.equal(resolve(COMPUTE_FIXTURE_PATH), resolve(FIXTURE));
  // CRLF → LF: com core.autocrlf o checkout no Windows troca o fim de linha do JSON.
  const gravada = readFileSync(FIXTURE, "utf8").split("\r\n").join("\n");
  assert.ok(
    gravada === buildComputeFixtureText(),
    "fixture desatualizada: rode `npx tsx scripts/generate-lead-economics-compute-fixture.ts` em frontend/",
  );
});
