import { useCallback, useEffect, useRef } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/endpoints";
import { FETCHED_AT_FIELD, markAnalyticsChanged, readLocalChangeMarks } from "@/lib/api/analyticsPersister";
import { isManagerRowsQueryKey } from "@/lib/api/hooks";
import type { RankingsRequest, RankingsResponse } from "@/lib/api/schemas";
import { useFilters } from "@/lib/hooks/useFilters";
import { useAppAuthReady } from "@/lib/hooks/useAppAuthReady";
import { logger } from "@/lib/utils/logger";

// TTL client-side espelhando o server-side (5 min por pack). O guard do servidor é o
// autoritativo; este só evita requests obviamente redundantes.
const CLIENT_TTL_MS = 5 * 60 * 1000;
// Delay no mount: não competir com o carregamento inicial da página (rankings em voo).
const MOUNT_DELAY_MS = 3000;
// Teto da espera pela carga em voo antes de invalidar (ver esperarCargaTerminar).
const ESPERA_CARGA_MAX_MS = 60_000;

/**
 * Espera a consulta do Manager em voo terminar antes de invalidar o cache.
 *
 * Invalidar com a carga no meio a CANCELA e recomeça do zero (o padrão do TanStack é
 * cancelRefetch) — na carga fria da manhã, o status mudado da noite jogava fora 15 s
 * de disco e repetia tudo. Esperar também garante que a resposta em voo, pedida
 * antes de o status ser gravado, não fique valendo com o status velho.
 */
export async function esperarCargaTerminar(
  emVoo: () => number,
  dormir: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
  limiteMs: number = ESPERA_CARGA_MAX_MS,
): Promise<void> {
  const fim = Date.now() + limiteMs;
  while (emVoo() > 0 && Date.now() < fim) await dormir(500);
}

type Linha = Record<string, unknown>;

/**
 * Troca, pela chave da linha, as linhas da resposta em cache pelas que voltaram da
 * consulta cirúrgica. A posição fica (a ordem é da tela inteira; a das linhas novas é
 * relativa só a elas); linha que não está no cache (fora da página) é ignorada.
 */
export function trocarLinhas<T extends { data?: Linha[] | null }>(atual: T, novas: Linha[], fetchedAt?: number): T {
  const porChave = new Map(novas.map((r) => [String(r.group_key ?? r.ad_id ?? ""), r]));
  const data = (atual.data ?? []).map((r) => porChave.get(String(r.group_key ?? r.ad_id ?? "")) ?? r);
  return { ...atual, data, ...(fetchedAt !== undefined ? { [FETCHED_AT_FIELD]: fetchedAt } : {}) };
}

type BuscarLinhas = (params: RankingsRequest) => Promise<RankingsResponse>;

/**
 * (205) Atualização cirúrgica: em vez de jogar fora a resposta inteira do Manager porque
 * meia dúzia de anúncios mudou de status, pede de volta SÓ as linhas que os contêm (a
 * mesma consulta, restrita a elas) e as troca no cache. No caso medido (13 packs, 550
 * linhas de criativo) a tela inteira custava 2,9 s quente e 26,8 s frio no banco.
 *
 * - Só a tabela que está NA TELA é atualizada assim. As outras entradas em memória ficam
 *   marcadas para buscar quando voltarem à tela; as do disco, pelo marco de mudança.
 * - Aba de anúncio recebe só os anúncios; a de conjunto/campanha, também os pais. Só pai
 *   mudou (`escopo = "parents"`) = nenhum anúncio = a aba de anúncio nem é consultada.
 * - A resposta atualizada volta ao disco com a hora deste pedido — senão a próxima
 *   recarga descartaria a entrada (anterior ao marco) e pagaria a consulta inteira. Só
 *   quando a base já estava em dia antes deste sync: uma base velha continua velha.
 * - Qualquer falha cai no caminho de antes: buscar a tabela inteira.
 */
export async function atualizarLinhasTocadas(
  qc: QueryClient,
  adIds: string[],
  parentIds: string[],
  escopo: "all" | "parents",
  buscar: BuscarLinhas = (params) => api.analytics.getAdPerformance(params),
): Promise<void> {
  const antes = readLocalChangeMarks();
  markAnalyticsChanged(escopo);
  const pedidoEm = Date.now();

  const tabelas = qc.getQueryCache().findAll({ queryKey: ["analytics", "rankings"], predicate: (q) => isManagerRowsQueryKey(q.queryKey) });
  for (const q of tabelas) {
    const porPai = q.queryKey[4] === "adset_id" || q.queryKey[4] === "campaign_id";
    const tocados = porPai ? [...adIds, ...parentIds] : adIds;
    if (tocados.length === 0) continue;

    const ativa = q.isActive();
    const params = (q.meta as { rankingsParams?: RankingsRequest } | undefined)?.rankingsParams;
    const base = q.state.data as (RankingsResponse & Record<string, unknown>) | undefined;
    const inteira = () => qc.invalidateQueries(
      { queryKey: q.queryKey, exact: true, refetchType: ativa ? "active" : "none" },
      { cancelRefetch: false },
    );
    if (!ativa || !params || !base || q.state.isInvalidated) {
      await inteira();
      continue;
    }
    try {
      const res = await buscar({ ...params, touched_ids: tocados, offset: 0, limit: 100000 });
      const marco = porPai ? Math.max(antes.all, antes.parents) : antes.all;
      const emDia = (Number(base[FETCHED_AT_FIELD]) || 0) >= marco;
      qc.setQueryData(q.queryKey, (atual: RankingsResponse | undefined) =>
        atual ? trocarLinhas(atual as { data?: Linha[] }, (res.data ?? []) as Linha[], emDia ? pedidoEm : undefined) : atual);
    } catch (e) {
      logger.warn("[useStatusFocusSync] atualização cirúrgica falhou; tabela inteira", e);
      await inteira();
    }
  }
  // Detalhes (filhos, modal do anúncio): vêm de outra função; seguem o caminho de antes.
  if (escopo === "all") {
    await qc.invalidateQueries(
      { queryKey: ["analytics", "rankings"], refetchType: "active", predicate: (q) => !isManagerRowsQueryKey(q.queryKey) },
      { cancelRefetch: false },
    );
  }
}

/**
 * Sync de status on-focus: ao montar a página e ao voltar o foco/visibilidade da aba,
 * pede ao backend para reler do Meta o effective_status dos ads e dos pais
 * (campanhas/adsets) dos packs selecionados. Cobre mudanças feitas FORA do Hookify
 * (Ads Manager) entre refreshes de pack — toggles feitos aqui já se auto-sincronizam.
 *
 * Só invalida os caches de rankings quando o backend confirmou que algum pack foi
 * de fato sincronizado (`synced.length > 0`) — pack dentro do TTL devolve `skipped`
 * e não dispara refetch.
 *
 * Fase 2 do cache (2026-08-26/27): o banco só é tocado quando o dado mudou. O backend
 * devolve `changed_ads` (linhas de `ads` cujo status mudou) e `changed_parents`
 * (conjuntos/campanhas cujo status ou orçamento mudou). Anúncio mudou → invalida tudo;
 * só pai mudou → só as visões de conjunto/campanha; nada mudou → nada (o cache
 * restaurado do disco continua valendo). Backend antigo (sem os campos) = "pode ter
 * mudado", comportamento anterior.
 */
export function useStatusFocusSync(): void {
  const qc = useQueryClient();
  const { isAuthorized } = useAppAuthReady();
  const { selectedPackIds } = useFilters();
  const lastRunRef = useRef(0);
  const inFlightRef = useRef(false);

  const packIdsKey = Array.from(selectedPackIds).sort().join(",");

  // Seleção de packs mudou → libera o TTL client-side (o server-side segue protegendo o
  // Meta por pack; packs já sincronizados voltam como "skipped").
  useEffect(() => {
    lastRunRef.current = 0;
  }, [packIdsKey]);

  const runSync = useCallback(async () => {
    if (!isAuthorized || !packIdsKey) return;
    const now = Date.now();
    if (inFlightRef.current || now - lastRunRef.current < CLIENT_TTL_MS) return;
    inFlightRef.current = true;
    lastRunRef.current = now;
    try {
      const res = await api.facebook.syncPacksStatus(packIdsKey.split(","));
      if (res.failed.length > 0) {
        // O servidor libera o slot TTL dos packs que falharam para permitir retry no próximo
        // focus — liberar o TTL client-side também, senão o retry fica inalcançável por 5 min.
        lastRunRef.current = 0;
      }
      if (res.synced.length > 0) {
        const changedAds = typeof res.changed_ads === "number" ? res.changed_ads : null;
        const changedParents = typeof res.changed_parents === "number" ? res.changed_parents : null;
        if (changedAds !== 0 || changedParents !== 0) {
          await esperarCargaTerminar(() => qc.isFetching({ queryKey: ["analytics", "rankings"] }));
        }
        const adIds = res.changed_ad_ids;
        const parentIds = res.changed_parent_ids;
        // (205) Sabendo QUAIS mudaram: só as linhas deles (o marco de mudança vai junto).
        if (changedAds !== null && changedParents !== null && Array.isArray(adIds) && Array.isArray(parentIds)) {
          if (changedAds > 0 || changedParents > 0) {
            await atualizarLinhasTocadas(qc, adIds, parentIds, changedAds > 0 ? "all" : "parents");
          }
        // O marco vem antes: a invalidação só alcança o que está em memória, e um período
        // visitado antes (só no disco) voltaria com o status da hora em que foi buscado.
        } else if (changedAds === null || changedAds > 0) {
          markAnalyticsChanged("all");
          await qc.invalidateQueries({ queryKey: ["analytics", "rankings"], refetchType: "active" }, { cancelRefetch: false });
        } else if (changedParents === null || changedParents > 0) {
          markAnalyticsChanged("parents");
          await qc.invalidateQueries({
            queryKey: ["analytics", "rankings"],
            refetchType: "active",
            predicate: (q) => q.queryKey[4] === "adset_id" || q.queryKey[4] === "campaign_id",
          }, { cancelRefetch: false });
        }
      }
    } catch (e) {
      // Best-effort: falha de sync não deve incomodar o usuário; TTL liberado para retry.
      lastRunRef.current = 0;
      logger.warn("[useStatusFocusSync] sync falhou", e);
    } finally {
      inFlightRef.current = false;
    }
  }, [isAuthorized, packIdsKey, qc]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void runSync();
    }, MOUNT_DELAY_MS);

    const onFocus = () => {
      void runSync();
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") void runSync();
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [runSync]);
}
