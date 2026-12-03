import test from "node:test";
import assert from "node:assert/strict";

import { buildManagerComputedRow, computeManagerAverages, formatManagerChildMetricValue, getMetricNumericValueOrNull } from "@/lib/metrics";
import { resolveRowMqlCut, rowMqlCut } from "@/lib/utils/mqlMetrics";

/**
 * Corte de MQL por linha (plano-corte-mql-por-linha.md): cada linha do Manager usa o
 * corte dos packs dela, carimbado em `mql_leadscore_min`. Com um corte só na tela, tudo
 * dá o número de antes.
 */

const BY_PACK = { a: 40, b: 60, sem: null };

test("resolveRowMqlCut: a regra do SQL, linha a linha", () => {
  assert.equal(resolveRowMqlCut(["a"], BY_PACK), 40);
  assert.equal(resolveRowMqlCut(["b"], BY_PACK), 60);
  assert.equal(resolveRowMqlCut(["a", "a"], BY_PACK), 40);
  assert.equal(resolveRowMqlCut(["a", "b"], BY_PACK), null, "cortes diferentes: sem MQL honesto");
  assert.equal(resolveRowMqlCut(["a", "sem"], BY_PACK), null, "corte 40 com pack sem corte também diverge");
  assert.equal(resolveRowMqlCut(["sem"], BY_PACK), null);
  assert.equal(resolveRowMqlCut(["fora"], BY_PACK), null, "pack fora da seleção: corte desconhecido");
  // Sem pack_ids (payload antigo): todos os packs da tela — a regra de antes.
  assert.equal(resolveRowMqlCut(undefined, { a: 40, c: 40 }), 40);
  assert.equal(resolveRowMqlCut([], BY_PACK), null);
  assert.equal(resolveRowMqlCut(["a"], {}), null);
});

test("rowMqlCut: o carimbo vale sobre o corte da tela, inclusive quando é 'sem corte'", () => {
  assert.equal(rowMqlCut({ mql_leadscore_min: 60 }, 40), 60);
  assert.equal(rowMqlCut({ mql_leadscore_min: null }, 40), null);
  assert.equal(rowMqlCut({}, 40), 40, "linha sem carimbo (outras telas): o corte da tela");
  assert.equal(rowMqlCut(null, 40), 40);
});

// Notas: 30, 50, 70 (1 de cada) → com corte 40: 2 MQLs; com corte 60: 1 MQL.
const histogram = { "30": 1, "50": 1, "70": 1 };
const rowA = { pack_ids: ["a"], spend: 100, leadscore_histogram: histogram, mql_leadscore_min: 40 };
const rowB = { pack_ids: ["b"], spend: 300, leadscore_histogram: histogram, mql_leadscore_min: 60 };
const rowMixed = { pack_ids: ["a", "b"], spend: 1000, leadscore_histogram: histogram, mql_leadscore_min: null };

test("cada linha conta MQL com o próprio corte; a mista fica sem", () => {
  const ctx = { mqlLeadscoreMin: null };
  assert.equal(getMetricNumericValueOrNull(rowA, "mqls", ctx), 2);
  assert.equal(getMetricNumericValueOrNull(rowB, "mqls", ctx), 1);
  assert.equal(getMetricNumericValueOrNull(rowMixed, "mqls", ctx), null);
  assert.equal(getMetricNumericValueOrNull(rowA, "cpmql", ctx), 50);
  assert.equal(getMetricNumericValueOrNull(rowB, "mql_rate", ctx), 1 / 3);
  assert.equal(getMetricNumericValueOrNull(rowMixed, "cpmql", ctx), null);
});

test("média: soma os MQLs de cada linha; CPMQL e % MQL sem o gasto e os leads da linha sem corte", () => {
  const avg = computeManagerAverages([rowA, rowB, rowMixed] as any, { hasSheetIntegration: true, mqlLeadscoreMin: null });
  assert.equal(avg.mqls, 3 / 3, "soma 3 MQLs (2 + 1 + 0), média por linha como antes");
  assert.equal(avg.cpmql, (100 + 300) / 3, "o R$ 1.000 da linha mista não entra");
  assert.equal(avg.mql_rate, 3 / 6, "os 3 leads da linha mista não entram");
  // Nenhuma linha com corte: sem taxa (antes saía 0%).
  assert.equal(computeManagerAverages([rowMixed] as any, { hasSheetIntegration: true, mqlLeadscoreMin: null }).mql_rate, null);
});

test("diferencial: um corte só na tela — carimbado ou não, a média é a de antes (200 casos)", () => {
  let seed = 7;
  const rng = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
  for (let i = 0; i < 200; i++) {
    const cut = Math.floor(rng() * 100);
    const rows = Array.from({ length: 1 + Math.floor(rng() * 8) }, () => {
      const h: Record<string, number> = {};
      for (let k = 0; k < 5; k++) h[String(Math.floor(rng() * 120))] = 1 + Math.floor(rng() * 4);
      return { pack_ids: ["a"], spend: Math.round(rng() * 100000) / 100, leadscore_histogram: h };
    });
    const before = computeManagerAverages(rows as any, { hasSheetIntegration: true, mqlLeadscoreMin: cut });
    const stamped = computeManagerAverages(rows.map((row) => ({ ...row, mql_leadscore_min: cut })) as any, { hasSheetIntegration: true, mqlLeadscoreMin: null });
    for (const key of ["mqls", "cpmql", "mql_rate", "leadscore_avg"] as const) {
      assert.equal(stamped[key], before[key], `caso ${i}: ${key}`);
    }
  }
});

test("linha filha sem corte: MQLs, CPMQL e % MQL são '—', nunca 0", () => {
  const built = (row: Record<string, unknown>) => buildManagerComputedRow(row as any, { mqlLeadscoreMin: null });
  assert.equal(formatManagerChildMetricValue("mqls", built(rowMixed)), "—");
  assert.equal(formatManagerChildMetricValue("cpmql", built(rowMixed)), "—");
  assert.equal(formatManagerChildMetricValue("mql_rate", built(rowMixed)), "—");
  assert.equal(getMetricNumericValueOrNull(built(rowMixed), "mqls", {}), null, "o 0 não pode voltar como dado gravado");
  assert.equal(formatManagerChildMetricValue("mqls", built(rowA)), "2");
  // Corte definido e nenhum lead no corte é 0 de verdade, não "—".
  assert.equal(formatManagerChildMetricValue("mqls", built({ ...rowA, leadscore_histogram: { "10": 3 } })), "0");
});
