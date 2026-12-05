import test from "node:test";
import assert from "node:assert/strict";
import * as React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { MetricCell } from "../MetricCell";
import { computeManagerAverages } from "@/lib/metrics/manager";

// O tsx compila o JSX do componente no modo clássico (React.createElement).
(globalThis as { React?: typeof React }).React = React;

/**
 * Linha sem corte de MQL (junta packs com cortes diferentes): o número é "—" e o
 * sparkline de MQL não desenha — a série do banco conta cada dia pelo corte de cada
 * pack, e mostraria barras ao lado de um número que não existe.
 */
const series = { axis: ["2026-12-01", "2026-12-02"], mqls: [3, 5], spend: [10, 10], cpmql: [3.33, 2], mql_rate: [0.5, 0.5] };

function render(row: Record<string, unknown>): string {
  return renderToStaticMarkup(
    React.createElement(MetricCell as any, {
      row: { group_key: "k", series, ...row },
      value: "—",
      metric: "mqls",
      getRowKey: () => "k",
      byKey: new Map(),
      cellMode: "trend",
      averages: computeManagerAverages([]),
      formatCurrency: (n: number) => String(n),
      hasSheetIntegration: true,
      mqlLeadscoreMin: null,
    }),
  );
}

test("linha com corte desenha as barras de MQL; a sem corte não", () => {
  const withCut = render({ mql_leadscore_min: 40 });
  const mixed = render({ mql_leadscore_min: null });
  const heights = (html: string) => [...html.matchAll(/height:(\d+)%/g)].map((m) => Number(m[1]));
  assert.deepEqual(heights(withCut), [60, 100], "3 e 5 MQLs");
  // Barra "sem dado" = altura 0% (sobra só a linha de 2px do min-h-0.5, commit a83b2ef).
  assert.ok(heights(mixed).length === 2 && heights(mixed).every((h) => h === 0), "só as barras de 'sem dado'");
});
