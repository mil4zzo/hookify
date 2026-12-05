import { test } from "node:test";
import assert from "node:assert/strict";

import type { ChatListWidget } from "@/lib/api/schemas";
import { splitByWidgets } from "../widgets";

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
