import test from "node:test";
import assert from "node:assert/strict";
import type { LeadEconomics } from "../leadEconomics";
import { leadEconomicsToDraft } from "../leadEconomicsDraft";
import { presetBodyFromForm, presetToForm } from "../judgmentPresets";

/** Preset de critério (217): formulário → critério inteiro do preset, e de volta. */

const DOC: LeadEconomics = {
  products: [{ id: "p1", name: "Mentoria", ticket: 3000, contribution_margin: 0.55, target_margin: 0.4 }],
  bands: [
    { min: null, product: "p1", conversion: 0.005 },
    { min: 70, product: "p1", conversion: 0.04 },
  ],
};

test("o preset leva só o que o formulário define, e a economia mesmo intocada", () => {
  const out = presetBodyFromForm({ mql: "70", targets: { "conversion:lead": "10", "conversion:buy": "" } }, leadEconomicsToDraft(DOC));
  assert.equal(out.kind, "ok");
  if (out.kind !== "ok") return;
  assert.equal(out.body.mql_leadscore_min, 70);
  assert.deepEqual(out.body.target_cpr, { "conversion:lead": 10 });
  assert.equal(out.body.lead_economics?.products[0].ticket, 3000);
});

test("formulário vazio não vira preset; número inválido acusa o campo", () => {
  assert.deepEqual(presetBodyFromForm({ mql: "", targets: { "conversion:lead": "" } }, null), { kind: "empty" });
  const bad = presetBodyFromForm({ mql: "", targets: { "conversion:lead": "-1" } }, null);
  assert.equal(bad.kind === "error" && bad.field, "target");
});

test("preset de volta ao formulário: evento só do preset entra na lista", () => {
  const out = presetToForm({ mql_leadscore_min: 70, target_cpr: { "conversion:buy": 50 } }, ["conversion:lead"]);
  assert.deepEqual(out.types, ["conversion:lead", "conversion:buy"]);
  assert.deepEqual(out.form, { mql: "70", targets: { "conversion:lead": "", "conversion:buy": "50" } });
  assert.equal(out.economics, null);
});
