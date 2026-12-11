/**
 * Gerador da fixture de paridade do diagnóstico "o que mudou" (contrato TS × espelho Python).
 *
 * COMO RODAR (de dentro de frontend/):
 *
 *   npx tsx scripts/generate-diagnostics-fixture.ts
 *
 * Reescreve `lib/metrics/__tests__/fixtures/diagnostics_cases.json`. Depois:
 *
 *   npx tsx --test lib/metrics/__tests__/diagnostics.test.ts
 *   (em backend/) venv/Scripts/python -m pytest tests/test_chat_explain_change.py
 *
 * POR QUE EXISTE
 *
 * A decomposição (LMDI-I por fator + shift-share por anúncio) vive em `lib/metrics/diagnostics.ts`
 * e ganhou um espelho Python (`backend/app/services/chat/explain_change_tool.py`) para o chat e o
 * MCP. Os `expected` daqui são o que `decomposePack` + `attributeAllDriversToAds` calculam — nunca
 * escritos à mão — e o Python tem de dar o mesmo número (tolerância 1e-9 relativa: `Math.log` do
 * V8 e o `log` da libc podem diferir no último bit).
 */
import { writeFileSync } from "fs";
import { join } from "path";
import {
  attributeAllDriversToAds,
  decomposePack,
  type AdDaySnapshot,
  type AdTwoDaySnapshot,
  type DiagnosticTarget,
} from "../lib/metrics/diagnostics";

export const DIAGNOSTICS_FIXTURE_PATH = join(__dirname, "..", "lib", "metrics", "__tests__", "fixtures", "diagnostics_cases.json");

// LCG de semente fixa: a fixture é a mesma em toda máquina.
function rng(seed: number) {
  let s = seed >>> 0;
  const next = () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
  return { next, int: (lo: number, hi: number) => lo + Math.floor(next() * (hi - lo + 1)), chance: (p: number) => next() < p };
}

type Case = { name: string; target: DiagnosticTarget; snaps: AdTwoDaySnapshot[] };

function randomDay(r: ReturnType<typeof rng>, withMql: boolean): AdDaySnapshot {
  if (r.chance(0.12)) return { spend: 0, impressions: 0, inlineLinkClicks: 0, lpv: 0, results: 0, mqls: withMql ? 0 : null };
  const impressions = r.int(50, 60000);
  const inline = Math.floor(impressions * (0.002 + r.next() * 0.03));
  const lpv = Math.floor(inline * (0.3 + r.next() * 0.7));
  const results = Math.floor(lpv * r.next() * 0.4);
  const mqls = withMql ? Math.floor(results * r.next()) : null;
  return { spend: Math.round(impressions * (0.005 + r.next() * 0.05) * 100) / 100, impressions, inlineLinkClicks: inline, lpv, results, mqls };
}

function buildCases(): Case[] {
  const r = rng(20261211);
  const cases: Case[] = [];
  for (let i = 0; i < 40; i++) {
    const target: DiagnosticTarget = i % 4 === 3 ? "cpmql" : "cpr";
    const n = r.int(1, 12);
    const snaps = Array.from({ length: n }, (_, k) => ({
      adKey: `ad${k}`,
      prev: randomDay(r, target === "cpmql"),
      last: randomDay(r, target === "cpmql"),
    }));
    cases.push({ name: `sorteio:${i}`, target, snaps });
  }
  const d = (spend: number, impressions: number, inlineLinkClicks: number, lpv: number, results: number, mqls: number | null = null): AdDaySnapshot =>
    ({ spend, impressions, inlineLinkClicks, lpv, results, mqls });
  cases.push({ name: "borda:sem-resultado-em-A", target: "cpr", snaps: [{ adKey: "x", prev: d(100, 10000, 200, 150, 0), last: d(120, 11000, 210, 160, 5) }] });
  cases.push({ name: "borda:A-sem-entrega", target: "cpr", snaps: [{ adKey: "x", prev: d(0, 0, 0, 0, 0), last: d(120, 11000, 210, 160, 5) }] });
  // Formulário instantâneo: resultado sem LPV — connect rate e conversão de página sem conta, sobra resíduo.
  cases.push({ name: "borda:formulario-sem-lpv", target: "cpr", snaps: [
    { adKey: "f1", prev: d(300, 30000, 600, 0, 40), last: d(420, 33000, 640, 0, 38) },
    { adKey: "f2", prev: d(100, 9000, 150, 0, 12), last: d(60, 7000, 120, 0, 9) },
  ] });
  cases.push({ name: "borda:anuncio-so-em-B", target: "cpr", snaps: [
    { adKey: "velho", prev: d(500, 50000, 1000, 700, 50), last: d(200, 21000, 400, 280, 18) },
    { adKey: "novo", prev: d(0, 0, 0, 0, 0), last: d(400, 30000, 500, 300, 20) },
  ] });
  cases.push({ name: "borda:mql-nulo-num-anuncio", target: "cpmql", snaps: [
    { adKey: "a", prev: d(500, 50000, 1000, 700, 50, 20), last: d(600, 52000, 1100, 720, 45, 15) },
    { adKey: "b", prev: d(100, 9000, 200, 150, 10, null), last: d(80, 8000, 150, 100, 8, 4) },
  ] });
  cases.push({ name: "borda:nada-mudou", target: "cpr", snaps: [{ adKey: "x", prev: d(100, 10000, 200, 150, 10), last: d(100, 10000, 200, 150, 10) }] });
  return cases;
}

export function buildDiagnosticsFixtureText(): string {
  const out = buildCases().map((c) => {
    const decomposition = decomposePack(c.snaps, { target: c.target });
    return JSON.stringify({ ...c, expected: { decomposition, ads: attributeAllDriversToAds(c.snaps, decomposition) } });
  });
  return "[\n" + out.join(",\n") + "\n]\n";
}

if (require.main === module) {
  writeFileSync(DIAGNOSTICS_FIXTURE_PATH, buildDiagnosticsFixtureText(), "utf8");
  console.log(`fixture gravada em ${DIAGNOSTICS_FIXTURE_PATH}`);
}
