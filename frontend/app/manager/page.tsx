"use client";

import { useTranslations } from "next-intl";
import { useMemo, useState, useEffect, useLayoutEffect, useCallback, useRef, Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { ManagerTable } from "@/components/manager/ManagerTable";
import { MANAGER_CELL_MODE_STORAGE_KEY, readManagerCellMode, type ManagerCellMode } from "@/components/manager/managerCellMode";
import { PackConflictGuard } from "@/components/common/PackConflictGuard";
import { ManagerTableSkeleton } from "@/components/manager/ManagerTableSkeleton";
import { RankingsItem, RankingsRequest } from "@/lib/api/schemas";
import { useAdPerformance, useAdPerformanceSeries, useLeadPeriodCuts, usePacksFreshness } from "@/lib/api/hooks";
import { useAppAuthReady } from "@/lib/hooks/useAppAuthReady";
import { PageContainer } from "@/components/common/PageContainer";
import { AnalyticsWorkspace } from "@/components/common/layout";
import { logger } from "@/lib/utils/logger";
import { useFilters } from "@/lib/hooks/useFilters";
import { useFiltersStore } from "@/lib/store/filters";
import { readManagerLinkRules, readManagerLinkScope, readManagerLinkTab } from "@/lib/manager/managerLink";
import type { RuleTree } from "@/lib/rules/types";
import { useMqlCutByPack } from "@/lib/hooks/useMqlLeadscore";
import { resolveRowMqlCut } from "@/lib/utils/mqlMetrics";
import { useStatusFocusSync } from "@/lib/hooks/useStatusFocusSync";
import { usePacksLoading } from "@/components/layout/PacksLoader";
import { useAvailableConversionTypes } from "@/lib/hooks/useAvailableConversionTypes";
import { mapRankingRow, resolveGroupKey, type ManagerTab } from "@/lib/utils/mapRankingRow";
import { ANALYTICS_ALL_ROWS_LIMIT } from "@/lib/api/limits";
import { buildCustomColumnDefs, collectPackMappings } from "@/lib/metrics/customColumns";
import { setActiveCustomColumns } from "@/lib/metrics/customColumnsRegistry";

type ManagerRow = RankingsItem & { series_loading?: boolean; mql_leadscore_min?: number | null };

const GROUP_BY_BY_TAB: Record<ManagerTab, "ad_name" | "ad_id" | "adset_id" | "campaign_id"> = {
  "por-anuncio": "ad_name",
  individual:    "ad_id",
  "por-conjunto": "adset_id",
  "por-campanha": "campaign_id",
};

function ManagerPageFallback() {
  const t = useTranslations("manager");
  // Mesmos title/description/variant do render real para o cabeçalho não "piscar" ao
  // sair do fallback; ManagerTableSkeleton reproduz a cromo do ManagerTable em loading.
  return (
    <PageContainer
      title={t("title")}
      description={t("subtitle")}
      variant="analytics"
      className="min-h-0"
    >
      <AnalyticsWorkspace>
        <ManagerTableSkeleton />
      </AnalyticsWorkspace>
    </PageContainer>
  );
}

function ManagerPageContent() {
  const t = useTranslations("manager");
  const searchParams = useSearchParams();
  // Já na primeira renderização: a tabela carrega as regras da aba ao montar, e a do link vem depois.
  const [activeManagerTab, setActiveManagerTab] = useState<ManagerTab>(() => readManagerLinkTab(searchParams) ?? "por-anuncio");
  const { isClient, authStatus, onboardingStatus, isAuthorized } = useAppAuthReady();

  // ── Global filter state ────────────────────────────────────────────────────
  const {
    selectedPackIds,
    effectiveDateRange: dateRange,
    actionType,
    actionTypeOptions,
    packs,
    setPackPreferences,
    setDateRange,
    setUsePackDates,
    setActionType,
  } = useFilters();

  // Link "Ver no Manager" do chat: packs, período e evento viram o filtro global, uma vez.
  // Até lá a consulta espera — senão a tela pagaria uma carga inteira com o filtro antigo.
  const boundUserId = useFiltersStore((s) => s.boundUserId);
  const [linkScope, setLinkScope] = useState(() => readManagerLinkScope(searchParams));
  useEffect(() => {
    if (!linkScope || !boundUserId || packs.length === 0) return;
    const wanted = new Set(linkScope.packIds);
    // Todo pack conhecido entra no mapa: o que faltasse, o syncPacksOnLoad marcaria.
    setPackPreferences(Object.fromEntries(packs.map((p) => [p.id, wanted.has(p.id)])));
    if (linkScope.range) {
      setUsePackDates(false);
      setDateRange(linkScope.range);
    }
    if (linkScope.actionType) setActionType(linkScope.actionType);
    setLinkScope(null);
  }, [linkScope, boundUserId, packs, setPackPreferences, setUsePackDates, setDateRange, setActionType]);

  // Status fresco ao montar/voltar o foco: cobre mudanças feitas fora do Hookify.
  useStatusFocusSync();

  // `packsLoading` sozinho só serve ao estado visual (linha do isLoading da tabela).
  // Para GATEAR as queries pesadas ele não basta — ver o porquê de cada parte na
  // definição única de `packsReady`, em useAvailableConversionTypes.
  const { isLoading: packsLoading } = usePacksLoading();

  // Gate de readiness + união dos conversion_types dos packs selecionados (sync do
  // seletor de eventos). Consequência aqui: usuário sem packs → packsLen=0 → a query
  // não dispara, e isLoading={loading || packsLoading} já é false → estado vazio, não
  // skeleton infinito.
  const { packsReady } = useAvailableConversionTypes();

  // ── Page-specific state ────────────────────────────────────────────────────
  // Toggle de 3 posições do menu "Exibição": o que cada célula mostra acima do número.
  // "trend" é o único modo que consome séries — os outros dois não pedem nada ao backend.
  const [cellMode, setCellMode] = useState<ManagerCellMode>(() => readManagerCellMode());

  // ── Search params → initial filters ───────────────────────────────────────
  const initialRules = useMemo((): RuleTree | undefined => {
    const linkRules = readManagerLinkRules(searchParams);
    if (linkRules) return linkRules;
    const filter = searchParams.get("filter");
    const value = searchParams.get("value");
    const tab = searchParams.get("tab");

    if (filter && value && tab) {
      const validTabMap: Record<string, ManagerTab> = {
        ad_id: "individual",
        ad_name: "por-anuncio",
        adset_name: "por-conjunto",
        campaign_name: "por-campanha",
      };
      const expectedTab = validTabMap[filter];
      if (expectedTab && expectedTab === tab) {
        return { logic: "AND", conditions: [{ id: `url_${filter}`, type: "condition", field: filter, operator: "contains", value }] };
      }
    }
    return undefined;
  }, [searchParams]);

  // Sync active tab from URL deep-link — kept in useEffect so setState doesn't run during render
  useEffect(() => {
    const filter = searchParams.get("filter");
    const tab = searchParams.get("tab");
    if (!filter || !tab) return;
    const validTabMap: Record<string, ManagerTab> = {
      ad_id: "individual",
      ad_name: "por-anuncio",
      adset_name: "por-conjunto",
      campaign_name: "por-campanha",
    };
    const expectedTab = validTabMap[filter];
    if (expectedTab && expectedTab === tab) setActiveManagerTab(expectedTab);
  }, [searchParams]);

  // ── Derived from filters ───────────────────────────────────────────────────
  const endDate = useMemo(() => dateRange.end, [dateRange.end]);
  const activeGroupBy = GROUP_BY_BY_TAB[activeManagerTab];

  const hasSheetIntegration = useMemo(
    () => selectedPackIds.size > 0 && packs.some((p) => selectedPackIds.has(p.id) && !!p.sheet_integration),
    [packs, selectedPackIds],
  );
  // 140: colunas vinculadas da planilha nos packs selecionados. Só com alguma é que a
  // RPC agrega os histogramas (custo zero para quem não vincula coluna).
  const customMappings = useMemo(() => collectPackMappings(packs, selectedPackIds), [packs, selectedPackIds]);
  const hasCustomColumns = customMappings.length > 0;
  const customColumns = useMemo(() => buildCustomColumnDefs(customMappings), [customMappings]);
  // O motor de regra, a porta única de leitura de métrica e o export consultam a lista
  // pelo registro (não recebem prop). Publicar ANTES de renderizar a tabela: layout
  // effect, para o primeiro render com a lista já correta.
  useLayoutEffect(() => {
    setActiveCustomColumns(customColumns);
  }, [customColumns]);

  // ── Series state ───────────────────────────────────────────────────────────
  const SERIES_WINDOW = 5;
  const MAX_SERIES_GROUP_KEYS = 100;

  const [visibleSeriesKeys, setVisibleSeriesKeys] = useState<Record<ManagerTab, string[]>>({
    individual: [],
    "por-anuncio": [],
    "por-conjunto": [],
    "por-campanha": [],
  });
  const visibleKeysDebounceRef = useRef<Partial<Record<ManagerTab, ReturnType<typeof setTimeout>>>>({});
  const [seriesCacheByTab, setSeriesCacheByTab] = useState<Record<ManagerTab, Record<string, any>>>({
    individual: {},
    "por-anuncio": {},
    "por-conjunto": {},
    "por-campanha": {},
  });

  const selectedPackIdsKey = useMemo(() => Array.from(selectedPackIds).sort().join("|"), [selectedPackIds]);

  const mergeSeriesCache = useCallback((tab: ManagerTab, incoming: any) => {
    if (!incoming || typeof incoming !== "object") return;
    const entries = Object.entries(incoming);
    if (entries.length === 0) return;
    setSeriesCacheByTab((prev) => {
      const current = prev[tab] || {};
      let changed = false;
      const nextTabMap: Record<string, any> = { ...current };
      for (const [k, v] of entries) {
        if (!k) continue;
        if (nextTabMap[k] !== v) {
          nextTabMap[k] = v;
          changed = true;
        }
      }
      if (!changed) return prev;
      return { ...prev, [tab]: nextTabMap };
    });
  }, []);

  const handleTabChange = useCallback((tab: ManagerTab) => {
    setActiveManagerTab(tab);
    window.scrollTo(0, 0);
  }, []);

  const handleVisibleGroupKeysChange = useCallback(
    (tab: ManagerTab, keys: string[]) => {
      const normalized = Array.from(new Set((keys || []).map(String).filter(Boolean))).slice(0, MAX_SERIES_GROUP_KEYS);
      const previousTimer = visibleKeysDebounceRef.current[tab];
      if (previousTimer) clearTimeout(previousTimer);
      visibleKeysDebounceRef.current[tab] = setTimeout(() => {
        setVisibleSeriesKeys((prev) => {
          const current = prev[tab] || [];
          if (current.length === normalized.length && current.every((k, i) => k === normalized[i])) return prev;
          return { ...prev, [tab]: normalized };
        });
      }, 120);
    },
    [],
  );

  // Cleanup debounce timers
  useEffect(() => {
    return () => {
      const timers = visibleKeysDebounceRef.current;
      (Object.keys(timers) as Array<ManagerTab>).forEach((tab) => {
        const timer = timers[tab];
        if (timer) clearTimeout(timer);
      });
    };
  }, []);

  // Carimbo de frescor dos packs da seleção: muda no refresh e no sync de Leadscore.
  const { freshness: seriesFreshness } = usePacksFreshness(Array.from(selectedPackIds));

  // Clear series cache when filters change — e quando o DADO muda (213): só se pede a
  // série das linhas fora do cache, então sem isto a linha já vista ficaria velha.
  useEffect(() => {
    setSeriesCacheByTab({ individual: {}, "por-anuncio": {}, "por-conjunto": {}, "por-campanha": {} });
  }, [dateRange.start, dateRange.end, actionType, selectedPackIdsKey, seriesFreshness]);

  // Clear series cache when pack data is refreshed (ads changed, old series are stale)
  useEffect(() => {
    if (typeof window === "undefined") return;
    const handleCacheUpdated = () => {
      setSeriesCacheByTab({ individual: {}, "por-anuncio": {}, "por-conjunto": {}, "por-campanha": {} });
    };
    window.addEventListener("hookify:pack-ads-cache-updated", handleCacheUpdated);
    return () => window.removeEventListener("hookify:pack-ads-cache-updated", handleCacheUpdated);
  }, []);

  // ── API request ────────────────────────────────────────────────────────────
  // Vigências da economia do lead (D33): sem elas, `undefined` e a consulta é a de antes.
  const leadPeriodCuts = useLeadPeriodCuts(Array.from(selectedPackIds));
  const managerRequest: RankingsRequest = useMemo(
    () => ({
      date_start: dateRange.start || "",
      date_stop: dateRange.end || "",
      group_by: activeGroupBy,
      action_type: actionType || undefined,
      // TODAS as linhas (161). Filtros, busca, somas do cabeçalho e seleção em massa
      // rodam no navegador: um corte aqui os faria enxergar só a fatia de maior gasto,
      // em silêncio. Se o teto de segurança estourar, a FilterBar avisa pelo
      // `pagination.total`.
      limit: ANALYTICS_ALL_ROWS_LIMIT,
      offset: 0,
      filters: {},
      pack_ids: Array.from(selectedPackIds),
      include_series: false,
      include_leadscore: hasSheetIntegration,
      include_custom: hasCustomColumns,
      series_window: SERIES_WINDOW,
      // available_conversion_types vem do metadado packs.conversion_types (union no refresh),
      // não do rankings — manter false pra não pagar o CTE extra que ~dobra o custo da query.
      include_available_conversion_types: false,
      // Os trechos vêm junto com os leads: sem planilha não há o que separar.
      lead_period_starts: hasSheetIntegration ? leadPeriodCuts : undefined,
    }),
    [dateRange.start, dateRange.end, activeGroupBy, selectedPackIds, actionType, hasSheetIntegration, hasCustomColumns, leadPeriodCuts],
  );

  const { data: managerData, isLoading: loading, error: managerError, refetch: refetchManager, isFetching: managerFetching } = useAdPerformance(
    managerRequest,
    isAuthorized && packsReady && !linkScope && !!dateRange.start && !!dateRange.end,
  );

  // ── Derived from API data ──────────────────────────────────────────────────
  const serverData = managerData?.data || null;

  // ── Series request ─────────────────────────────────────────────────────────
  const activeSeriesKeys = visibleSeriesKeys[activeManagerTab];
  const activeSeriesCache = seriesCacheByTab[activeManagerTab];
  // Só pede o que ainda não está no cache: voltar a rolagem não recalcula linha já vista (213).
  const seriesKeysToFetch = useMemo(
    () => activeSeriesKeys.filter((k) => !!k && !activeSeriesCache[k]),
    [activeSeriesKeys, activeSeriesCache],
  );

  const managerSeriesRequest = useMemo(
    () => ({
      date_start: dateRange.start || "",
      date_stop: dateRange.end || "",
      group_by: activeGroupBy,
      action_type: actionType || undefined,
      pack_ids: Array.from(selectedPackIds),
      filters: {},
      group_keys: seriesKeysToFetch,
      window: SERIES_WINDOW,
    }),
    [dateRange.start, dateRange.end, activeGroupBy, actionType, selectedPackIds, seriesKeysToFetch],
  );

  const showTrends = cellMode === "trend";
  const shouldFetchSeries = showTrends && seriesKeysToFetch.length > 0;
  const { data: managerSeriesData, isError: managerSeriesError } = useAdPerformanceSeries(managerSeriesRequest, shouldFetchSeries);

  useEffect(() => {
    mergeSeriesCache(activeManagerTab, (managerSeriesData as any)?.series_by_group);
  }, [managerSeriesData, mergeSeriesCache, activeManagerTab]);

  const pendingSeriesKeys = useMemo(() => {
    if (!showTrends || managerSeriesError) return new Set<string>();
    return new Set(seriesKeysToFetch);
  }, [seriesKeysToFetch, showTrends, managerSeriesError]);

  const seriesPriming = useMemo(
    () => showTrends && !managerSeriesError && activeSeriesKeys.length === 0,
    [showTrends, managerSeriesError, activeSeriesKeys],
  );

  // ── Data mapping ───────────────────────────────────────────────────────────
  // Corte de MQL POR LINHA: cada uma leva o corte dos packs dela (plano-corte-mql-por-linha.md).
  const mqlCutByPack = useMqlCutByPack();
  const baseMapped = useMemo(() => {
    if (!serverData || serverData.length === 0) return [] as any[];
    return serverData.map((row: any): ManagerRow => ({
      ...mapRankingRow(row, actionType, activeManagerTab),
      mql_leadscore_min: resolveRowMqlCut(row.pack_ids, mqlCutByPack),
    }));
  }, [serverData, actionType, activeManagerTab, mqlCutByPack]);

  const adsForTable = useMemo(() => {
    if (baseMapped.length === 0 || !showTrends) return baseMapped;
    let changed = false;
    const result = baseMapped.map((row) => {
      const groupKey = resolveGroupKey(row, activeManagerTab);
      const series = activeSeriesCache[groupKey] || null;
      const seriesLoading = !managerSeriesError && !series && (seriesPriming || pendingSeriesKeys.has(groupKey));
      if (row.series === series && row.series_loading === seriesLoading) return row;
      changed = true;
      return { ...row, series, series_loading: seriesLoading };
    });
    return changed ? result : baseMapped;
  }, [baseMapped, showTrends, activeSeriesCache, pendingSeriesKeys, seriesPriming, managerSeriesError, activeManagerTab]);

  // ── Averages ───────────────────────────────────────────────────────────────
  const activeServerAverages = (managerData as any)?.averages ?? null;

  // Sem toast: a própria tabela mostra o erro (com "Tentar de novo") no lugar das linhas.
  useEffect(() => {
    if (managerError) logger.error("Erro ao buscar manager:", managerError);
  }, [managerError]);

  // Nota (2026-08-26): aqui havia `usePacksAds(selectedPacks)` desde o commit que
  // criou o Manager, com o resultado nunca consumido. Ele baixava TODAS as linhas
  // de `ads` de cada pack selecionado (select *, ~3,4 kB por linha x ate ~5.700
  // linhas = ~19 MB crus / 3-4 MB comprimidos POR PACK) em toda carga fria, e
  // essas requisicoes disputavam o banco com a do proprio Manager -- medido:
  // ad-performance foi de ~11 s para 23 s com tres delas em voo. A tabela do
  // Manager recebe tudo de que precisa do /rankings; quem realmente usa o mapa
  // de ads e o useAdPerformancePipeline (Plano/GOLD), que o busca por conta
  // propria e tem cache em IndexedDB.

  // ── Handlers ───────────────────────────────────────────────────────────────
  const handleCellModeChange = (mode: ManagerCellMode) => {
    setCellMode(mode);
    try {
      localStorage.setItem(MANAGER_CELL_MODE_STORAGE_KEY, mode);
    } catch (e) {
      logger.error("Erro ao salvar cellMode no localStorage:", e);
    }
  };

  // ── Render ─────────────────────────────────────────────────────────────────
  if (!isClient) {
    return <ManagerPageFallback />;
  }

  if (authStatus !== "authorized") {
    return <ManagerPageFallback />;
  }

  if (onboardingStatus === "requires_onboarding") {
    return <ManagerPageFallback />;
  }

  return (
    <PageContainer
      title={t("title")}
      description={t("subtitle")}
      variant="analytics"
      className="min-h-0"
    >
      <AnalyticsWorkspace>
        {/* Camada 3: selecao com packs em conflito cross-silo bloqueia a analise.
            O sinal do servidor (overlap, camada 2) cobre grafo defasado. */}
        <PackConflictGuard serverOverlapRows={(managerData as any)?.overlap?.rows ?? null}>
        <ManagerTable
          ads={adsForTable}
          groupByAdName
          activeTab={activeManagerTab}
          onTabChange={handleTabChange}
          selectedPackIds={Array.from(selectedPackIds)}
          onVisibleGroupKeysChange={handleVisibleGroupKeysChange}
          actionType={actionType}
          endDate={endDate}
          dateStart={dateRange.start}
          dateStop={dateRange.end}
          availableConversionTypes={actionTypeOptions}
          cellMode={cellMode}
          onCellModeChange={handleCellModeChange}
          hasSheetIntegration={hasSheetIntegration}
          customColumns={customColumns}
          names={(managerData as any)?.names}
          // Após um erro, isLoading fica false no refetch: sem o 3º termo o "Tentar de novo" não dava sinal de vida.
          isLoading={loading || packsLoading || (!!managerError && managerFetching)}
          isError={!!managerError && !loading && packsReady}
          onRetry={refetchManager}
          serverTotal={(managerData as any)?.pagination?.total ?? null}
          initialRules={initialRules}
          averagesOverride={(() => {
            // "Média do conjunto" (headers + dialog de detalhe) = média PONDERADA de TODOS
            // os ads do pack (backend `averages`) — a média real que bate com o Meta. Não usar
            // média dos validados: métrica é sempre sobre todos (princípio das métricas globais).
            const base = activeServerAverages || null;
            if (!base) return undefined;
            const per = (base as any).per_action_type || {};
            const perSel = actionType ? per[actionType] : undefined;
            const defaultPerSel = actionType && !perSel ? { cpr: 0, page_conv: 0, results: 0 } : perSel;
            return {
              hook: typeof base.hook === "number" ? base.hook : null,
              hold_rate: typeof base.hold_rate === "number" ? base.hold_rate : null,
              video_watched_p50: typeof base.video_watched_p50 === "number" ? base.video_watched_p50 : null,
              video_watched_p75: typeof base.video_watched_p75 === "number" ? base.video_watched_p75 : null,
              scroll_stop: typeof base.scroll_stop === "number" ? base.scroll_stop : null,
              ctr: typeof base.ctr === "number" ? base.ctr : null,
              website_ctr: typeof base.website_ctr === "number" ? base.website_ctr : null,
              connect_rate: typeof base.connect_rate === "number" ? base.connect_rate : null,
              cpm: typeof base.cpm === "number" ? base.cpm : null,
              cpr: defaultPerSel && typeof defaultPerSel.cpr === "number" ? defaultPerSel.cpr : null,
              page_conv: defaultPerSel && typeof defaultPerSel.page_conv === "number" ? defaultPerSel.page_conv : null,
            } as any;
          })()}
        />
        </PackConflictGuard>
      </AnalyticsWorkspace>
    </PageContainer>
  );
}

export default function ManagerPage() {
  return (
    <Suspense fallback={<ManagerPageFallback />}>
      <ManagerPageContent />
    </Suspense>
  );
}
