/**
 * Gerador da fixture de paridade da CONTA da economia do lead (contrato TS × espelho Python).
 *
 * COMO RODAR (de dentro de frontend/):
 *
 *   npx tsx scripts/generate-lead-economics-compute-fixture.ts
 *
 * Reescreve `lib/utils/__tests__/fixtures/lead_economics_compute_cases.json`. Depois:
 *
 *   npx tsx --test lib/utils/__tests__/leadEconomicsCompute.test.ts
 *   (em backend/) venv/Scripts/python -m pytest tests/test_lead_economics_compute.py
 *
 * POR QUE EXISTE
 *
 * A conta (CPL Max, CPL Real, Margem, Leads com nota) vive no navegador e ganhou um
 * espelho Python (`backend/app/services/lead_economics.py`) para o chat e o MCP. Dois
 * lugares só não divergem se um teste os prender: os `expected` daqui são o que o
 * CONTRATO (este TS) calcula — nunca escritos à mão — e o Python tem de dar o MESMO
 * número, bit a bit. O teste TS confere que a fixture gravada é exatamente o texto que
 * este script gera: mudar a conta no TS sem regenerar quebra o teste TS; regenerar
 * quebra o Python até o espelho acompanhar.
 *
 * As entradas são sorteadas com semente fixa (cadastros com 1 a 3 produtos, 1 a 4
 * faixas, ajustes, vigências; linhas com 0 a 8 notas, gasto número/texto/nulo; 1 a 3
 * packs por linha, com cadastro igual, igual com outros ids, diferente ou ausente) e
 * mais alguns casos de borda escritos à mão.
 */
import { readFileSync, writeFileSync } from "fs";
import { join, relative } from "path";
import {
  aggregateRowsLeadEconomics,
  getRowLeadEconomics,
  leadMarginStatus,
  normalizeLeadEconomics,
  type LeadEconomics,
  type LeadEconomicsByPack,
  type LeadEconomicsResult,
  type LeadEconomicsRowSource,
} from "../lib/utils/leadEconomics";

export const COMPUTE_FIXTURE_PATH = join(__dirname, "..", "lib", "utils", "__tests__", "fixtures", "lead_economics_compute_cases.json");

// LCG de semente fixa: a fixture é a mesma em toda máquina.
function rng(seed: number) {
  let s = seed >>> 0;
  const next = () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
  return {
    next,
    int: (lo: number, hi: number) => lo + Math.floor(next() * (hi - lo + 1)),
    pick: <T>(xs: readonly T[]) => xs[Math.floor(next() * xs.length)],
    chance: (p: number) => next() < p,
  };
}

type R = ReturnType<typeof rng>;

const SCORES = [0, 5, 12.5, 20, 30, 33.333333, 40, 50, 59.9, 60, 70, 75.5, 80, 90, 99, 100];

function randomConfig(r: R, productIds: string[]): unknown {
  const nProducts = r.int(1, 3);
  const products = Array.from({ length: nProducts }, (_, i) => {
    const contribution = r.pick([0.2, 0.35, 0.5, 0.8, 1]);
    return {
      id: productIds[i],
      name: `Produto ${i + 1}`,
      ticket: r.pick([97, 497, 1997, 3000, 12.9]),
      contribution_margin: contribution,
      target_margin: r.pick([0, 0.1, 0.15]), // sempre < sobra (mínimo 0,2)
    };
  });
  const bands = (n: number) => {
    // Fisher-Yates parcial: `sort` com comparador aleatório depende do algoritmo do motor.
    const pool = [...SCORES];
    for (let i = 0; i < n - 1; i++) {
      const j = r.int(i, pool.length - 1);
      [pool[i], pool[j]] = [pool[j], pool[i]];
    }
    const mins = pool.slice(0, n - 1).sort((a, b) => a - b);
    return Array.from({ length: n }, (_, i) => ({
      min: i === 0 ? null : mins[i - 1],
      product: products[r.int(0, nProducts - 1)].id,
      conversion: r.pick([0, 0.001, 0.01, 0.02, 0.05, 0.1, 0.3]),
    }));
  };
  const config: Record<string, unknown> = { products, bands: bands(r.int(1, 4)) };
  if (r.chance(0.3)) {
    const starts = ["2026-10-01", "2026-10-15", "2026-11-01"].filter(() => r.chance(0.6));
    if (starts.length) config.periods = starts.map((start) => ({ start, bands: bands(r.int(1, 3)) }));
  }
  if (r.chance(0.3)) config.pack_spend_share = r.pick([0.25, 0.5, 1]);
  if (r.chance(0.3)) config.ad_tax = r.pick([0, 0.1215]);
  if (r.chance(0.3)) config.sales_coverage = r.pick([0.6, 0.85, 1]);
  return config;
}

function randomHistogram(r: R): Record<string, number> {
  const h: Record<string, number> = {};
  const n = r.int(0, 8);
  for (let i = 0; i < n; i++) h[String(r.pick(SCORES))] = r.pick([0, 1, 2, 3, 7, 19, 50, -1]);
  return h;
}

function randomSpend(r: R): unknown {
  return r.pick([0, 12.5, 100, 1234.56, 99999.99, null, "250.75", "", "abc"]);
}

interface ComputeCase {
  name: string;
  by_pack: Record<string, unknown>;
  rows: LeadEconomicsRowSource[];
}

function buildCases(): ComputeCase[] {
  const r = rng(20261203);
  const cases: ComputeCase[] = [];
  for (let c = 0; c < 300; c++) {
    const nPacks = r.int(1, 3);
    const packIds = Array.from({ length: nPacks }, (_, i) => `pack-${i + 1}`);
    const base = randomConfig(r, ["p1", "p2", "p3"]);
    const byPack: Record<string, unknown> = {};
    for (const pid of packIds) {
      const kind = r.pick(["same", "same", "same-other-ids", "other", "none"]);
      if (kind === "same") byPack[pid] = base;
      else if (kind === "same-other-ids") byPack[pid] = JSON.parse(JSON.stringify(base).replace(/"p([123])"/g, '"x$1"'));
      else if (kind === "other") byPack[pid] = randomConfig(r, ["q1", "q2", "q3"]);
      else byPack[pid] = null;
    }
    const cuts = Array.from(new Set(Object.values(byPack).flatMap((cfg) => ((cfg as { periods?: { start: string }[] } | null)?.periods ?? []).map((p) => p.start)))).sort();
    const rows: LeadEconomicsRowSource[] = Array.from({ length: r.int(1, 4) }, () => {
      const row: LeadEconomicsRowSource = {
        pack_ids: r.chance(0.1) ? [] : packIds.filter(() => r.chance(0.7)),
        spend: randomSpend(r),
        leadscore_histogram: randomHistogram(r),
      };
      if (cuts.length && !r.chance(0.1)) {
        // às vezes cortes velhos (sem o último início) — "period-split-stale"
        const rowCuts = r.chance(0.15) ? cuts.slice(0, -1) : cuts;
        const histograms: Record<string, unknown> = {};
        for (let t = 0; t <= rowCuts.length; t++) if (r.chance(0.8)) histograms[String(t)] = randomHistogram(r);
        row.leadscore_by_period = { cuts: rowCuts, histograms };
      }
      return row;
    });
    cases.push({ name: `sorteio-${c}`, by_pack: byPack, rows });
  }

  // Bordas à mão
  const cfg = { products: [{ id: "a", name: "A", ticket: 1000, contribution_margin: 0.5, target_margin: 0.2 }], bands: [{ min: null, product: "a", conversion: 0.02 }, { min: 60, product: "a", conversion: 0.1 }] };
  const one = (name: string, row: LeadEconomicsRowSource, byPack: Record<string, unknown> = { k: cfg }) => cases.push({ name, by_pack: byPack, rows: [row] });
  one("borda:nota-no-corte-vai-para-cima", { pack_ids: ["k"], spend: 50, leadscore_histogram: { "60": 10 } });
  one("borda:array-cru-com-null", { pack_ids: ["k"], spend: 50, leadscore_values: [null, 60, "70", 10] as unknown });
  one("borda:histograma-com-texto", { pack_ids: ["k"], spend: "50", leadscore_histogram: { "60": "3", "x": 2, "10": 2.9 } });
  one("borda:sem-lead", { pack_ids: ["k"], spend: 50, leadscore_histogram: {} });
  one("borda:conversao-zero-tudo", { pack_ids: ["k"], spend: 50, leadscore_histogram: { "10": 5 } }, { k: { ...cfg, bands: [{ min: null, product: "a", conversion: 0 }] } });
  one("borda:pack-sem-cadastro", { pack_ids: ["k", "z"], spend: 50, leadscore_histogram: { "70": 5 } }, { k: cfg, z: null });
  one("borda:linha-sem-pack-ids", { spend: 50, leadscore_histogram: { "70": 5 } });
  one("borda:cadastro-invalido-some", { pack_ids: ["k"], spend: 50, leadscore_histogram: { "70": 5 } }, { k: { products: [], bands: [] } });
  // Faixa de conversão 0 não enxerga o produto: dois packs que só diferem no ticket dele têm a MESMA economia.
  const zeroBand = (ticket: number) => ({
    products: [cfg.products[0], { id: "z", name: "Z", ticket, contribution_margin: 0.5, target_margin: 0 }],
    bands: [{ min: null, product: "z", conversion: 0 }, { min: 60, product: "a", conversion: 0.1 }],
  });
  one("borda:conversao-zero-nao-separa-economias", { pack_ids: ["k", "w"], spend: 50, leadscore_histogram: { "10": 3, "70": 5 } }, { k: zeroBand(100), w: zeroBand(9999) });
  one("borda:nome-duplicado-a-leitura-tolera", { pack_ids: ["k"], spend: 50, leadscore_histogram: { "70": 5 } }, {
    k: { ...cfg, products: [cfg.products[0], { ...cfg.products[0], id: "b" }] },
  });
  // Bordas da revisão de 2026-12-04: entradas onde o Python divergia (ou caía) do JS.
  one("borda:qtd-infinita-conta-como-lead", { pack_ids: ["z"], spend: 0, leadscore_histogram: { "60": "Infinity" } }, { z: null });
  one("borda:nota-em-hexa-gigante", { pack_ids: ["k"], spend: 50, leadscore_histogram: { ["0x" + "f".repeat(300)]: 3, "70": 5 } });
  cases.push({
    name: "borda:gastos-estranhos",
    by_pack: { k: cfg },
    rows: [" 12.5 ", "1e3", "0x10", "Infinity", "-5", true, [], [12]].map((spend) => ({ pack_ids: ["k"], spend, leadscore_histogram: { "70": 5 } })),
  });
  const flat = { ...cfg, bands: [{ min: null, product: "a", conversion: 0.1 }] };
  one("borda:margem-exata-na-meta", { pack_ids: ["k"], spend: 300, leadscore_histogram: { "70": 10 } }, { k: flat });
  one("borda:amostra-19", { pack_ids: ["k"], spend: 50, leadscore_histogram: { "70": 19 } });
  one("borda:amostra-20", { pack_ids: ["k"], spend: 50, leadscore_histogram: { "70": 20 } });
  return cases;
}

function serializeResult(result: LeadEconomicsResult): unknown {
  return {
    leadsScored: result.leadsScored,
    revenuePerLead: result.revenuePerLead,
    contributionPerLead: result.contributionPerLead,
    cplCeiling: result.cplCeiling,
    cplActual: result.cplActual,
    margin: result.margin,
    targetMargin: result.targetMargin,
    lowSample: result.lowSample,
    bands: result.bands.map((b) => ({
      index: b.index, min: b.min, max: b.max, product: b.product.id, conversion: b.conversion, leads: b.leads,
      share: b.share, revenuePerLead: b.revenuePerLead, contributionPerLead: b.contributionPerLead, ceilingPerLead: b.ceilingPerLead,
    })),
    periods: result.periods?.map((p) => ({ index: p.index, start: p.start, result: serializeResult(p.result) })) ?? null,
  };
}

function expectedFor(c: ComputeCase): unknown {
  const byPack: LeadEconomicsByPack = Object.fromEntries(Object.entries(c.by_pack).map(([k, v]) => [k, normalizeLeadEconomics(v) as LeadEconomics | null]));
  const rows = c.rows.map((row) => {
    const outcome = getRowLeadEconomics(row, byPack);
    return outcome.result
      ? { result: serializeResult(outcome.result), status: leadMarginStatus(outcome.result.margin, outcome.result.targetMargin) }
      : { unavailable: outcome.unavailable };
  });
  const summary = aggregateRowsLeadEconomics(c.rows, byPack);
  return { rows, aggregate: summary };
}

export function buildComputeFixtureText(): string {
  const cases = buildCases();
  const names = new Set<string>();
  for (const c of cases) {
    if (names.has(c.name)) throw new Error(`caso repetido: ${c.name}`);
    names.add(c.name);
  }
  // Um caso por linha: o diff de uma regeneração mostra quais casos mudaram, sem 1 MB de recuo.
  return "[\n" + cases.map((c) => JSON.stringify({ ...c, expected: expectedFor(c) })).join(",\n") + "\n]\n";
}

if (require.main === module) {
  const text = buildComputeFixtureText();
  writeFileSync(COMPUTE_FIXTURE_PATH, text, "utf8");
  if (readFileSync(COMPUTE_FIXTURE_PATH, "utf8") !== text) throw new Error("a fixture gravada não bate com o texto gerado");
  const cases = JSON.parse(text) as { expected: { rows: { result?: unknown; unavailable?: string }[] } }[];
  const tally: Record<string, number> = {};
  for (const c of cases) for (const row of c.expected.rows) tally[row.result ? "com-resultado" : row.unavailable!] = (tally[row.result ? "com-resultado" : row.unavailable!] ?? 0) + 1;
  console.log(`${cases.length} casos → ${relative(process.cwd(), COMPUTE_FIXTURE_PATH)}`, tally);
}
