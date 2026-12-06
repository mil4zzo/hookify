/**
 * O status-sync não pode derrubar a carga do Manager em voo (2026-12-05): invalidar no
 * meio a cancela e recomeça do zero — na carga fria, 15 s de disco jogados fora.
 */
import test from "node:test";
import assert from "node:assert/strict";
import { esperarCargaTerminar } from "../useStatusFocusSync";

test("espera a carga em voo terminar antes de seguir", async () => {
  let emVoo = 3;
  const dormidas: number[] = [];
  await esperarCargaTerminar(() => emVoo, async (ms) => { dormidas.push(ms); emVoo -= 1; });
  assert.equal(emVoo, 0);
  assert.equal(dormidas.length, 3);
});

test("sem carga em voo, segue na hora", async () => {
  let dormiu = false;
  await esperarCargaTerminar(() => 0, async () => { dormiu = true; });
  assert.equal(dormiu, false);
});

test("carga presa não segura o sync para sempre", async () => {
  const inicio = Date.now();
  await esperarCargaTerminar(() => 1, async () => { await new Promise((r) => setTimeout(r, 5)); }, 50);
  assert.ok(Date.now() - inicio < 1000);
});

// ---------------------------------------------------------------------------
// 205: atualização cirúrgica — só as linhas que contêm os anúncios que mudaram.
// ---------------------------------------------------------------------------
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { atualizarLinhasTocadas, trocarLinhas } from "../useStatusFocusSync";
import { FETCHED_AT_FIELD, markAnalyticsChanged } from "@/lib/api/analyticsPersister";

const linha = (k: string, st: string, extra: Record<string, unknown> = {}) => ({ group_key: k, ad_id: `rep-${k}`, effective_status: st, ...extra });
const chaveDaTabela = (groupBy: string) => ["analytics", "rankings", "2026-11-01", "2026-12-01", groupBy, "action:purchase", null, ["p1"]];

function montar(groupBy: string, data: Record<string, unknown>[], fetchedAt: number, ativa = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  const key = chaveDaTabela(groupBy);
  const params = { date_start: "2026-11-01", date_stop: "2026-12-01", group_by: groupBy, pack_ids: ["p1"], limit: 500, offset: 0 };
  let buscasInteiras = 0;
  qc.setQueryDefaults(key, {
    queryFn: async () => { buscasInteiras += 1; return { data, [FETCHED_AT_FIELD]: Date.now() }; },
    meta: { rankingsParams: params },
  });
  qc.setQueryData(key, { data, [FETCHED_AT_FIELD]: fetchedAt });
  const parar = ativa ? new QueryObserver(qc, { queryKey: key, meta: { rankingsParams: params } }).subscribe(() => {}) : () => {};
  return { qc, key, params, parar, inteiras: () => buscasInteiras };
}

test("trocarLinhas: troca pela chave, mantém a posição e ignora o que não está na página", () => {
  const atual = { data: [linha("a", "ACTIVE"), linha("b", "ACTIVE"), linha("c", "PAUSED")], [FETCHED_AT_FIELD]: 1 };
  const out = trocarLinhas(atual, [linha("b", "PAUSED", { row_order: 0 }), linha("z", "ACTIVE")], 99);
  assert.deepEqual(out.data!.map((r) => [r.group_key, r.effective_status]), [["a", "ACTIVE"], ["b", "PAUSED"], ["c", "PAUSED"]]);
  assert.equal((out as Record<string, unknown>)[FETCHED_AT_FIELD], 99);
  assert.equal(out.data![0], atual.data[0], "linha não tocada é o mesmo objeto (memo da célula)");
});

test("tabela na tela: pede só as linhas tocadas, troca no cache e renova a hora do disco", async () => {
  const { qc, key, parar, inteiras } = montar("ad_name", [linha("a", "ACTIVE"), linha("b", "ACTIVE")], Date.now() - 5000);
  const antes = Date.now();
  const pedidos: unknown[] = [];
  await atualizarLinhasTocadas(qc, ["ad9"], [], "all", async (p) => { pedidos.push(p); return { data: [linha("b", "PAUSED")] } as never; });
  parar();
  assert.equal(pedidos.length, 1);
  const p = pedidos[0] as Record<string, unknown>;
  assert.deepEqual(p.touched_ids, ["ad9"]);
  assert.equal(p.offset, 0);
  assert.equal(p.limit, 100000);
  const cache = qc.getQueryData(key) as Record<string, any>;
  assert.deepEqual(cache.data.map((r: any) => r.effective_status), ["ACTIVE", "PAUSED"]);
  assert.ok(cache[FETCHED_AT_FIELD] >= antes, "a resposta trocada vale no disco depois do marco");
  assert.equal(inteiras(), 0, "não buscou a tabela inteira");
});

test("base anterior a outra mudança não ganha hora nova (continua vencida no disco)", async () => {
  const { qc, key, parar } = montar("ad_name", [linha("a", "ACTIVE")], 1);
  markAnalyticsChanged("all");   // mudança anterior que esta base não viu
  await atualizarLinhasTocadas(qc, ["ad9"], [], "all", async () => ({ data: [linha("a", "PAUSED")] } as never));
  parar();
  assert.equal((qc.getQueryData(key) as Record<string, unknown>)[FETCHED_AT_FIELD], 1);
});

test("só conjunto/campanha mudou: a aba de anúncio nem é consultada", async () => {
  const { qc, parar } = montar("ad_name", [linha("a", "ACTIVE")], Date.now());
  let pedidos = 0;
  await atualizarLinhasTocadas(qc, [], ["s1"], "parents", async () => { pedidos += 1; return { data: [] } as never; });
  parar();
  assert.equal(pedidos, 0);
});

test("aba de conjunto recebe os anúncios E os conjuntos tocados", async () => {
  const { qc, parar } = montar("adset_id", [linha("s1", "ACTIVE")], Date.now());
  const pedidos: any[] = [];
  await atualizarLinhasTocadas(qc, ["ad9"], ["s1"], "all", async (p) => { pedidos.push(p); return { data: [] } as never; });
  parar();
  assert.deepEqual(pedidos[0].touched_ids, ["ad9", "s1"]);
});

test("falha da consulta cirúrgica cai na tabela inteira", async () => {
  const { qc, parar, inteiras } = montar("ad_name", [linha("a", "ACTIVE")], Date.now());
  await atualizarLinhasTocadas(qc, ["ad9"], [], "all", async () => { throw new Error("500"); });
  await new Promise((r) => setTimeout(r, 10));
  parar();
  assert.equal(inteiras(), 1);
});

test("tabela fora da tela não é buscada agora: fica marcada para quando voltar", async () => {
  const { qc, key, inteiras } = montar("ad_name", [linha("a", "ACTIVE")], Date.now(), false);
  let pedidos = 0;
  await atualizarLinhasTocadas(qc, ["ad9"], [], "all", async () => { pedidos += 1; return { data: [] } as never; });
  assert.equal(pedidos, 0);
  assert.equal(inteiras(), 0);
  assert.equal(qc.getQueryState(key)?.isInvalidated, true);
});
