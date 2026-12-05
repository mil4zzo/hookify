import { test } from "node:test";
import assert from "node:assert/strict";

import type { ChatListWidget } from "@/lib/api/schemas";
import { bestIndexes, metricDelta, splitByWidgets } from "../widgets";

const w = (id: string): ChatListWidget => ({ type: "lista_anuncios", id, colunas: [], linhas: [], total: 0 });
const msg = (...ids: string[]) => ({
  tool_calls: [
    { tool: "run_query", input: {}, duration_ms: 1 },
    ...ids.map((id) => ({ tool: "list_ads", input: {}, duration_ms: 1, widget: w(id) })),
  ],
});

test("a tabela entra onde o modelo citou, entre os textos", () => {
  const segs = splitByWidgets("São **150**.\n\n{{lista-1}}\n\nO melhor é A.", msg("lista-1"));
  assert.deepEqual(segs.map((s) => (s.kind === "text" ? s.text.trim() : `[${s.widget.id}]`)), ["São **150**.", "[lista-1]", "O melhor é A."]);
});

test("id inventado some; citada duas vezes aparece uma; esquecida vai para o fim", () => {
  const segs = splitByWidgets("{{lista-9}} a {{lista-1}} b {{lista-1}}", msg("lista-1", "lista-2"));
  assert.deepEqual(segs.map((s) => (s.kind === "text" ? s.text.trim() : `[${s.widget.id}]`)), ["a", "[lista-1]", "b", "[lista-2]"]);
});

test("variação: p.p. em porcentagem, % no resto, e o lado bom pela métrica", () => {
  assert.deepEqual(metricDelta(52.3, 33.3, "percent", "maior", "pt-BR"), { text: "+19 p.p.", tone: "better" });
  assert.deepEqual(metricDelta(118, 100, "money", "menor", "pt-BR"), { text: "+18%", tone: "worse" });
  assert.deepEqual(metricDelta(80, 100, "money", "menor", "pt-BR"), { text: "−20%", tone: "better" });
  assert.deepEqual(metricDelta(112, 100, "money", null, "pt-BR"), { text: "+12%", tone: "neutral" });
  assert.equal(metricDelta(null, 100, "money", "menor", "pt-BR"), null);
  assert.equal(metricDelta(5, 0, "money", "menor", "pt-BR"), null);
});

test("melhor de cada linha: empate marca os dois; sem lado ou um valor só, nenhum", () => {
  assert.deepEqual(bestIndexes([39.2, 48.1], "menor"), [0]);
  assert.deepEqual(bestIndexes([1.4, 1.4, 1.2], "maior"), [0, 1]);
  assert.deepEqual(bestIndexes([2333, 5883], null), []);
  assert.deepEqual(bestIndexes([null, 3], "maior"), []);
});
