"use client";

import { useTranslations } from "next-intl";
import type { ManagerItemKind } from "./managerItemKind";
import React, { useMemo, useState, useEffect, useCallback, useRef, startTransition, useDeferredValue } from "react";
import { Button } from "@/components/ui/button";
import { AppDialog } from "@/components/common/AppDialog";
import { useFormatCurrency } from "@/lib/utils/currency";
import dynamic from "next/dynamic";

const AdDetailsDialog = dynamic(() => import("@/components/ads/AdDetailsDialog").then((m) => m.AdDetailsDialog), { ssr: false });
import { createColumnHelper, getCoreRowModel, getSortedRowModel, getFilteredRowModel, useReactTable, ColumnFiltersState, SortingState, ColumnSizingState, RowSelectionState } from "@tanstack/react-table";
import type { ColumnDef } from "@tanstack/react-table";
import { IconDeviceTablet, IconBorderAll, IconFolder, IconPlayCardA, IconDownload, IconMaximize, IconMinimize, IconAdjustmentsHorizontal, IconChevronDown, IconShare2 } from "@tabler/icons-react";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, DropdownMenuSeparator } from "@/components/ui/dropdown-menu";
import { ToggleSwitch } from "@/components/common/ToggleSwitch";
import { TriStateToggle, type TriStateToggleOption } from "@/components/common/TriStateToggle";
import { MANAGER_CELL_MODES, type ManagerCellMode } from "@/components/manager/managerCellMode";
import { ManagerExportDialog } from "@/components/manager/ManagerExportDialog";
import { ShareCreateDialog } from "@/components/manager/ShareCreateDialog";
import { RankingsItem, type RankingsRowTag } from "@/lib/api/schemas";
import { useMqlLeadscore } from "@/lib/hooks/useMqlLeadscore";
import { useLeadEconomicsByPack } from "@/lib/hooks/useLeadEconomics";
import { useSettingsModalStore } from "@/lib/store/settingsModal";
import { useManagerAverages } from "@/lib/hooks/useManagerAverages";
import { useFilteredAverages } from "@/lib/hooks/useFilteredAverages";
import { useSelectionAverages } from "@/lib/hooks/useSelectionAverages";
import { createManagerTableColumns } from "@/components/manager/managerTableColumns";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { TabbedContentItem, type TabItem } from "@/components/common/TabbedContent";
import { TabbedWorkspace, TableWorkspace } from "@/components/common/layout";
const AdsetDetailsDialog = dynamic(() => import("@/components/ads/AdsetDetailsDialog").then((m) => m.AdsetDetailsDialog), { ssr: false });
import { SearchInputWithClear } from "@/components/common/SearchInputWithClear";
import { FilterBar } from "@/components/manager/FilterBar";
import { BulkActionsBar } from "@/components/common/BulkActionsBar";
import { buildManagerBulkActions } from "@/components/manager/managerBulkActions";
import { BulkTagDialog } from "@/components/manager/BulkTagDialog";
import { useBulkBudgetJobStore } from "@/lib/store/bulkBudgetJob";
import { TagScopeProvider } from "@/components/manager/TagScopeProvider";
import { ManagerColumnFilter, type ManagerColumnType } from "@/components/common/ManagerColumnFilter";
import { MANAGER_COLUMN_RENDER_ORDER } from "@/components/manager/managerColumns";
import { deselectVisible, selectVisible } from "@/components/common/filterListBulk";
import { isCustomColumnKey, type CustomColumnDef } from "@/lib/metrics/customColumns";
import { TableContent } from "@/components/manager/TableContent";
import { ManagerDrillModal } from "@/components/manager/ManagerDrillModal";
import { useDrillState, type DrillKind } from "@/lib/manager/useDrillState";
import { useDebouncedSessionStorage } from "@/lib/hooks/useDebouncedSessionStorage";
import { logger } from "@/lib/utils/logger";
import {
  MANAGER_RULES_COLUMN_ID,
  countRestrictiveConditions,
  getFilteredFieldIds,
  getManagerRulesStorageKey,
  isManagerRuleFieldVisible,
  loadManagerRules,
  pruneRulesForVisibleFields,
  toggleManagerBelowTargetFilter,
} from "@/lib/manager/managerRules";
import { hasBelowTargetFilter } from "@/lib/rules/leadMarginFilter";
import { isEmptyRuleTree, type RuleTree } from "@/lib/rules/types";
import { LEAD_MARGIN_STATUS_FIELD_ID } from "@/lib/rules/fields";
import type { RuleNameDictionary } from "@/lib/rules/evaluate";
import { buildGroupedMetricBaseSeries, formatManagerAverageValue, type ManagerAverages } from "@/lib/metrics";
import { isManagerColumnAvailable, loadManagerColumnPreferences, normalizeManagerColumnOrder, saveManagerColumnPreferences, type ManagerColumnPreferences } from "@/components/manager/managerColumnPreferences";

/** Referência estável para "nenhuma coluna vinculada" — evita re-normalizar as preferências a cada render. */
const EMPTY_CUSTOM_COLUMNS: ReadonlyArray<CustomColumnDef> = [];
import { useProvenanceIndex } from "@/lib/manager/provenance";
import { computeBudgetTotals, EMPTY_MANAGER_BUDGET_TOTALS, type BudgetSubsetTotals, type ManagerBudgetTotals } from "@/lib/manager/budget";
import { buildRuleDimensionOptions } from "@/lib/rules/dimensionOptions";
import { useAdAccountsDb } from "@/lib/api/hooks";
import { isTerminalEntityStatus, useBulkEntityStatusControl, type AdEntityType } from "@/lib/hooks/useAdStatusControl";
import { showLoading, dismissToast, showInfo } from "@/lib/utils/toast";
import { cn } from "@/lib/utils/cn";

type Ad = RankingsItem;

/** Referência estável para filtros vazios — evita que TanStack Table detecte "mudança" quando o array é [] em ambos os renders */
const EMPTY_FILTERS: ColumnFiltersState = [];

interface ManagerTableProps {
  ads: Ad[];
  groupByAdName?: boolean;
  activeTab?: "individual" | "por-anuncio" | "por-conjunto" | "por-campanha";
  onTabChange?: (tab: "individual" | "por-anuncio" | "por-conjunto" | "por-campanha") => void;
  /** Dataset para a aba Individual (group_by=ad_id) */
  adsIndividual?: Ad[];
  /** Loading específico da aba Individual */
  isLoadingIndividual?: boolean;
  /** Dataset para a aba Por conjunto (group_by=adset_id) */
  adsAdset?: Ad[];
  /** Loading específico da aba Por conjunto */
  isLoadingAdset?: boolean;
  /** Dataset para a aba Por campanha (group_by=campaign_id) */
  adsCampaign?: Ad[];
  /** Loading específico da aba Por campanha */
  isLoadingCampaign?: boolean;
  actionType?: string;
  selectedPackIds?: string[];
  endDate?: string;
  dateStart?: string;
  dateStop?: string;
  availableConversionTypes?: string[];
  /** O que cada célula de métrica mostra acima do número (só o valor / variação / tendência). */
  cellMode?: ManagerCellMode;
  /** Setter do toggle de 3 posições — permite hospedar o controle dentro do menu "Exibição". */
  onCellModeChange?: (mode: ManagerCellMode) => void;
  averagesOverride?: {
    hook: number | null;
    hold_rate?: number | null;
    video_watched_p50?: number | null;
    video_watched_p75?: number | null;
    scroll_stop: number | null;
    ctr: number | null;
    website_ctr: number | null;
    connect_rate: number | null;
    cpm: number | null;
    cpr: number | null;
    cpc?: number | null;
    cplc?: number | null;
    page_conv: number | null;
  };
  /** Indica se há integração de planilha (Google Sheets) em pelo menos um dos packs selecionados */
  hasSheetIntegration?: boolean;
  /**
   * 140: colunas vinculadas da planilha nos packs selecionados. Viram colunas opcionais
   * (desligadas por padrão) anexadas após as fixas; a mesma lista está publicada no
   * registro ativo (`setActiveCustomColumns`) para o motor de regra e a porta de leitura
   * de métrica — aqui ela viaja por prop porque a tabela precisa re-renderizar com ela.
   */
  customColumns?: ReadonlyArray<CustomColumnDef>;
  /**
   * Dicionário id → nome de campanhas e conjuntos desta resposta (migration 136).
   * Sem ele, uma regra sobre "Nome da campanha" é IGNORADA em vez de responder com
   * o nome do representante — a mentira que a v136 veio corrigir.
   */
  names?: RuleNameDictionary;
  /** Indica se os dados estão sendo carregados */
  isLoading?: boolean;
  /** Indica que a requisição de `ads` falhou (ex: timeout do RPC) */
  isError?: boolean;
  /** Refaz a requisição que falhou — botão "Tentar de novo" do estado de erro. */
  onRetry?: () => void;
  /** Filtros iniciais a serem aplicados (ex: vindos de query params da URL) */
  /** Filtro de entrada (link do chat, busca global): aplicado uma vez, liga as colunas que ele filtra. */
  initialRules?: RuleTree;
  /**
   * `pagination.total` da RPC: quantos grupos existem de fato no período. Quando
   * maior que o que chegou, a FilterBar avisa que a tabela está truncada — filtro
   * e seleção em massa só enxergam o que foi carregado.
   */
  serverTotal?: number | null;
  /** Callback para informar chaves de grupo visiveis no viewport da tabela atual. */
  onVisibleGroupKeysChange?: (tab: "individual" | "por-anuncio" | "por-conjunto" | "por-campanha", keys: string[]) => void;
}

const columnHelper = createColumnHelper<Ad>();

const STORAGE_KEY_VIEW_MODE = "hookify-manager-view-mode";
const STORAGE_KEY_COLOR_METRICS = "hookify-manager-color-metrics";

// Map vazio estável para byKey quando server series existem (evita re-criação de columns)
const EMPTY_SERIES_MAP = new Map<string, any>();

// Tipo para o modo de visualização
type ViewMode = "detailed" | "minimal";

const MANAGER_TABS = [
  { value: "por-anuncio", labelKey: "creatives", icon: IconPlayCardA },
  { value: "por-campanha", labelKey: "byCampaign", icon: IconFolder },
  { value: "por-conjunto", labelKey: "byAdset", icon: IconBorderAll },
  { value: "individual", labelKey: "byAd", icon: IconDeviceTablet },
] as const;

// SortIcon foi movido para `managerTableMetricColumns.tsx` junto do factory de colunas.

// ExpandedChildrenRow / CampaignChildrenRow são reusados como conteúdo do ManagerDrillModal.

export function ManagerTable({ ads, groupByAdName = true, activeTab, onTabChange, adsIndividual, isLoadingIndividual, adsAdset, isLoadingAdset, adsCampaign, isLoadingCampaign, actionType = "", selectedPackIds = [], endDate, dateStart, dateStop, availableConversionTypes = [], cellMode = "trend", onCellModeChange, averagesOverride, hasSheetIntegration = false, customColumns = EMPTY_CUSTOM_COLUMNS, names, isLoading = false, isError = false, onRetry, initialRules, onVisibleGroupKeysChange, serverTotal }: ManagerTableProps) {
  const t = useTranslations("manager");
  const tBulk = useTranslations("manager.bulk");
  const tTabs = useTranslations("manager.tabs");
  const cellModeOptions = useMemo(
    () => MANAGER_CELL_MODES.map((value) => ({ value, label: t(`cellMode.${value}.label`), hint: t(`cellMode.${value}.hint`) })) as unknown as readonly [TriStateToggleOption<ManagerCellMode>, TriStateToggleOption<ManagerCellMode>, TriStateToggleOption<ManagerCellMode>],
    [t],
  );
  const managerTabs: TabItem[] = useMemo(
    () => MANAGER_TABS.map((tab) => ({ value: tab.value, label: tTabs(tab.labelKey), icon: tab.icon })),
    [tTabs],
  );
  type ManagerTab = "individual" | "por-anuncio" | "por-conjunto" | "por-campanha";
  const initialTab = (activeTab ?? "por-anuncio") as ManagerTab;
  const [internalTab, setInternalTab] = useState<ManagerTab>(initialTab);
  const currentTab = (activeTab ?? internalTab) as ManagerTab;

  // Use debounced session storage to batch writes and reduce I/O
  const debouncedStorage = useDebouncedSessionStorage(500);

  // Visibilidade + ordem das colunas vivem juntas (mesma preferência persistida, ver managerColumnPreferences).
  const [columnPreferences, setColumnPreferences] = useState<ManagerColumnPreferences>(() => loadManagerColumnPreferences(customColumns));
  const { active: activeColumns, order: columnOrder } = columnPreferences;

  /** Atualiza e persiste as preferências de coluna. O updater pode devolver `prev` para não mudar nada. */
  const updateColumnPreferences = useCallback((updater: (prev: ManagerColumnPreferences) => ManagerColumnPreferences) => {
    setColumnPreferences((prev) => {
      const next = updater(prev);
      if (next === prev) return prev;
      saveManagerColumnPreferences(next);
      return next;
    });
  }, []);

  // 140: a seleção de packs mudou as colunas vinculadas conhecidas — a ordem ganha as
  // novas no fim e perde as que saíram (a preferência delas fica guardada no storage e
  // volta com o pack). Sem isto, uma coluna nova não apareceria no seletor.
  const customColumnIds = useMemo(() => new Set<string>(customColumns.map((def) => def.key)), [customColumns]);
  useEffect(() => {
    setColumnPreferences((prev) => {
      const order = normalizeManagerColumnOrder(prev.order, customColumns);
      const same = order.length === prev.order.length && order.every((id, i) => id === prev.order[i]);
      if (same) return prev;
      const next = { ...prev, order };
      saveManagerColumnPreferences(next);
      return next;
    });
  }, [customColumns]);

  const setActiveColumns = useCallback(
    (updater: (prev: Set<ManagerColumnType>) => Set<ManagerColumnType>) => {
      updateColumnPreferences((prev) => {
        const nextActive = updater(prev.active);
        return nextActive === prev.active ? prev : { ...prev, active: nextActive };
      });
    },
    [updateColumnPreferences],
  );

  const handleReorderColumns = useCallback(
    (nextOrder: ManagerColumnType[]) => {
      updateColumnPreferences((prev) => ({ ...prev, order: nextOrder }));
    },
    [updateColumnPreferences],
  );

  // Estado para modo de visualização
  const loadViewMode = useCallback((): ViewMode => {
    if (typeof window === "undefined") return "detailed";
    try {
      const saved = sessionStorage.getItem(STORAGE_KEY_VIEW_MODE);
      if (saved === "minimal" || saved === "detailed") {
        return saved;
      }
      return "detailed";
    } catch (e) {
      logger.error("Erro ao carregar modo de visualização:", e);
      return "detailed";
    }
  }, []);

  const [viewMode, setViewMode] = useState<ViewMode>(() => loadViewMode());

  const handleViewModeChange = useCallback(
    (mode: ViewMode) => {
      setViewMode(mode);
      if (typeof window !== "undefined") {
        debouncedStorage.setItem(STORAGE_KEY_VIEW_MODE, mode);
      }
    },
    [debouncedStorage],
  );

  // Colorir o número das métricas pela distância da média (escala de 5 tons, igual aos sparklines).
  // Persistido em localStorage — preferência de exibição que deve valer entre sessões.
  const [colorMetricValue, setColorMetricValue] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    try {
      return localStorage.getItem(STORAGE_KEY_COLOR_METRICS) === "true";
    } catch (e) {
      return false;
    }
  });

  const handleColorMetricValueChange = useCallback((checked: boolean) => {
    setColorMetricValue(checked);
    try {
      localStorage.setItem(STORAGE_KEY_COLOR_METRICS, String(checked));
    } catch (e) {
      logger.error("Erro ao salvar preferência de colorir métricas:", e);
    }
  }, []);

  // Economia do lead de cada pack selecionado (D27): CPL Max e Margem se resolvem
  // por linha. Direto do store, como o corte de MQL mais abaixo. As duas colunas NÃO
  // entram nem saem de `activeColumns` sozinhas (ao contrário de cpmql/mqls logo abaixo):
  // a escolha do usuário fica guardada, e `isManagerColumnAvailable` decide se existem.
  const { byPack: leadEconomicsByPack, hasLeadEconomics } = useLeadEconomicsByPack();

  // Remover automaticamente cpmql e mqls quando hasSheetIntegration for false
  useEffect(() => {
    if (!hasSheetIntegration) {
      setActiveColumns((prev) => {
        const hasCpmql = prev.has("cpmql");
        const hasMqls = prev.has("mqls");
        if (!hasCpmql && !hasMqls) {
          // Nada a fazer, já estão removidas
          return prev;
        }
        const next = new Set(prev);
        if (hasCpmql) next.delete("cpmql");
        if (hasMqls) next.delete("mqls");
        return next;
      });
    }
  }, [hasSheetIntegration, setActiveColumns]);

  // Re-adicionar cpmql e mqls a activeColumns quando hasSheetIntegration passar a true (ex.: após packs carregarem)
  useEffect(() => {
    if (hasSheetIntegration) {
      setActiveColumns((prev) => {
        const needsCpmql = !prev.has("cpmql");
        const needsMqls = !prev.has("mqls");
        if (!needsCpmql && !needsMqls) return prev;
        const next = new Set(prev);
        if (needsCpmql) next.add("cpmql");
        if (needsMqls) next.add("mqls");
        return next;
      });
    }
  }, [hasSheetIntegration, setActiveColumns]);

  const isColumnEnabled = useCallback(
    (columnId: ManagerColumnType) => {
      // 140: coluna vinculada só existe enquanto algum pack selecionado tem o vínculo.
      if (isCustomColumnKey(columnId)) return customColumnIds.has(columnId);
      return isManagerColumnAvailable(columnId, { hasSheetIntegration, hasLeadEconomics });
    },
    [hasSheetIntegration, hasLeadEconomics, customColumnIds],
  );

  const handleToggleColumn = useCallback(
    (columnId: ManagerColumnType) => {
      setActiveColumns((prev) => {
        const next = new Set(prev);
        if (next.has(columnId)) {
          if (next.size <= 1) {
            // Garantir pelo menos 1 coluna selecionada (além de ad_name que é fixa)
            return prev;
          }
          next.delete(columnId);
        } else {
          next.add(columnId);
        }
        return next;
      });
    },
    [setActiveColumns],
  );

  // Bulk: marca as colunas habilitadas entre as VISÍVEIS na lista (a busca do popover já
  // filtrou; com busca vazia são todas). União com o que já estava marcado — coluna fora
  // da busca não é tocada. As desabilitadas continuam de fora (ex: cpmql/mqls sem planilha).
  const handleSelectAllColumns = useCallback((visibleIds: string[]) => {
    const enabled = visibleIds.filter((id) => isColumnEnabled(id as ManagerColumnType)) as ManagerColumnType[];
    setActiveColumns((prev) => selectVisible(prev, enabled));
  }, [isColumnEnabled, setActiveColumns]);

  // Bulk: desmarca só as VISÍVEIS (subtração; ver acima). 0 é um estado válido.
  const handleDeselectAllColumns = useCallback((visibleIds: string[]) => {
    setActiveColumns((prev) => deselectVisible(prev, visibleIds as ManagerColumnType[]));
  }, [setActiveColumns]);
  const handleTabChange = (value: string) => {
    const next = value as ManagerTab;
    if (activeTab === undefined) {
      setInternalTab(next);
    }
    setRowSelection({});
    onTabChange?.(next);
  };

  // Por aba:
  // - individual: por ad_id (sem agrupamento por nome)
  // - por-anuncio: agrupado por nome (comportamento atual)
  // - por-conjunto: por adset_id (sem agrupamento por nome)
  const groupByAdNameEffective = currentTab === "por-anuncio";
  const adsEffectiveRaw = currentTab === "individual" ? (adsIndividual ?? ads) : currentTab === "por-conjunto" ? (adsAdset ?? ads) : currentTab === "por-campanha" ? (adsCampaign ?? ads) : ads;
  // useDeferredValue permite que o React renderize a UI com os dados anteriores enquanto processa
  // os novos 2000+ items em background, evitando que a main thread trave por vários segundos.
  const adsEffective = useDeferredValue(adsEffectiveRaw);
  const isDeferredAdsPending = adsEffective !== adsEffectiveRaw;
  const isLoadingBase = currentTab === "individual" ? (isLoadingIndividual ?? isLoading) : currentTab === "por-conjunto" ? (isLoadingAdset ?? isLoading) : currentTab === "por-campanha" ? (isLoadingCampaign ?? isLoading) : isLoading;
  // Evita empty-state transitório: quando o fetch terminou e o dado bruto já chegou,
  // mas o valor deferido ainda não materializou as linhas na tabela.
  const shouldHoldLoadingForDeferred = !isLoadingBase && isDeferredAdsPending && adsEffective.length === 0 && adsEffectiveRaw.length > 0;
  // Mantém o comportamento anterior (loading guiado pelo fetch base), com exceção
  // do gap curto de defer acima para não piscar "Nenhum resultado".
  const isLoadingEffective = isLoadingBase || shouldHoldLoadingForDeferred;
  const [showSlowLoadingHint, setShowSlowLoadingHint] = useState(false);
  const slowLoadingTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (slowLoadingTimerRef.current) {
      clearTimeout(slowLoadingTimerRef.current);
      slowLoadingTimerRef.current = null;
    }

    if (!isLoadingEffective) {
      setShowSlowLoadingHint(false);
      return;
    }

    // Avoid noisy UI flashes; only show hint on sustained loading.
    slowLoadingTimerRef.current = setTimeout(() => {
      setShowSlowLoadingHint(true);
      slowLoadingTimerRef.current = null;
    }, 20000);

    return () => {
      if (slowLoadingTimerRef.current) {
        clearTimeout(slowLoadingTimerRef.current);
        slowLoadingTimerRef.current = null;
      }
    };
  }, [isLoadingEffective, currentTab]);

  const SLOW_LOADING_TOAST_ID = "manager-slow-loading";
  useEffect(() => {
    if (showSlowLoadingHint) {
      showLoading(t("slowLoading.body"), { id: SLOW_LOADING_TOAST_ID, eyebrow: t("slowLoading.title") });
    } else {
      dismissToast(SLOW_LOADING_TOAST_ID);
    }
    return () => { dismissToast(SLOW_LOADING_TOAST_ID); };
  }, [showSlowLoadingHint, t]);

  const [selectedAd, setSelectedAd] = useState<Ad | null>(null);
  const [selectedAdset, setSelectedAdset] = useState<{ adsetId: string; adsetName?: string | null } | null>(null);
  const hydratingTabRef = useRef<ManagerTab | null>(null);

  // Fullscreen: sobrepõe topbar/sidebar (z-sticky) com um overlay fixed z-overlay, dando toda a viewport à tabela.
  const [isFullscreen, setIsFullscreen] = useState(false);

  useEffect(() => {
    if (!isFullscreen) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Dialogs/menus Radix abertos consomem o Escape primeiro — não sair do fullscreen junto.
      if (document.querySelector('[data-state="open"][role="dialog"], [data-state="open"][role="menu"], [data-state="open"][role="listbox"]')) return;
      setIsFullscreen(false);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isFullscreen]);

  // Contexto de pack para ESCRITAS (status/budget em pack compartilhado). Estabilizado
  // por chave: `selectedPackIds` tem default `[]` (identidade nova a cada render) e as
  // colunas o consomem dentro de um useMemo pesado.
  const packCtxKey = useMemo(() => [...selectedPackIds].sort().join("|"), [selectedPackIds]);
  const packCtxIds = useMemo(() => (packCtxKey ? packCtxKey.split("|") : []), [packCtxKey]);

  // Drill state (URL-backed). Substitui a expansão inline por um modal único com breadcrumb.
  const drill = useDrillState();
  const drillOpenChainRef = useRef(drill.openChain);
  const drillCloseRef = useRef(drill.close);
  useEffect(() => {
    drillOpenChainRef.current = drill.openChain;
    drillCloseRef.current = drill.close;
  }, [drill.openChain, drill.close]);

  const handleOpenDrill = useCallback(
    (original: RankingsItem) => {
      const tabToKind: Record<ManagerTab, DrillKind | null> = {
        "por-anuncio": "adname",
        "por-conjunto": "adset",
        "por-campanha": "campaign",
        individual: null,
      };
      const kind = tabToKind[currentTab];
      if (!kind) return;

      // O drill abre já com a hierarquia completa acima do nível clicado — o breadcrumb
      // precisa mostrar campanha/conjunto mesmo quando o usuário não desceu por eles.
      // Ancestrais vêm do representante do grupo; para ad_name isso pode colapsar vários
      // conjuntos, e o modal marca o crumb como ambíguo ao carregar os filhos.
      const campaignId = String((original as any).campaign_id || "").trim();
      const campaignName = String((original as any).campaign_name || "") || null;
      const adsetId = String((original as any).adset_id || "").trim();
      const adsetName = String((original as any).adset_name || "") || null;
      const rowLabel = String((original as any).ad_name || "") || null;

      const chain: { kind: DrillKind; id: string; name?: string | null }[] = [];
      if (kind === "campaign") {
        if (!campaignId) return;
        chain.push({ kind: "campaign", id: campaignId, name: campaignName || rowLabel });
      } else if (kind === "adset") {
        if (!adsetId) return;
        if (campaignId) chain.push({ kind: "campaign", id: campaignId, name: campaignName });
        chain.push({ kind: "adset", id: adsetId, name: adsetName || rowLabel });
      } else {
        const adName = String(original.ad_name || "").trim();
        if (!adName) return;
        if (campaignId) chain.push({ kind: "campaign", id: campaignId, name: campaignName });
        if (adsetId) chain.push({ kind: "adset", id: adsetId, name: adsetName });
        chain.push({ kind: "adname", id: adName, name: adName });
      }
      drillOpenChainRef.current(chain);
    },
    [currentTab],
  );

  const getGlobalFilterStorageKey = (tab: ManagerTab) => `hookify-manager-global-filter:${tab}`;

  const loadGlobalFilter = (tab: ManagerTab): string => {
    if (typeof window === "undefined") return "";
    try {
      return sessionStorage.getItem(getGlobalFilterStorageKey(tab)) || "";
    } catch (e) {
      logger.error("Erro ao carregar globalFilter do sessionStorage:", e);
      return "";
    }
  };

  const [rowSelection, setRowSelection] = useState<RowSelectionState>({});
  // "Selecionados no topo". Opt-in: automático faria a linha pular debaixo do cursor a cada
  // checkbox marcado. Ligado, uma linha marcada depois SOBE na hora — que é o que se espera
  // de quem pediu isso explicitamente (juntar o 4º anúncio ao grupo que está comparando).
  const [pinSelectionToTop, setPinSelectionToTop] = useState(false);
  // A regra de filtro da aba — a MESMA árvore do Boards e do Critério.
  const [rules, setRulesRaw] = useState<RuleTree>(() => loadManagerRules(initialTab));

  // Wrapper com startTransition: mudanças de filtro (especialmente remoção do corte
  // de status) podem expor milhares de rows de uma vez. startTransition marca a
  // atualização como não-urgente, mantendo a UI responsiva durante o recálculo.
  const setRules: React.Dispatch<React.SetStateAction<RuleTree>> = useCallback((updater) => {
    startTransition(() => {
      setRulesRaw(updater);
    });
  }, []);

  // Campos citados por condição restritiva (funil no header) e o N de "Filtros (N)".
  const filteredFieldIds = useMemo(() => getFilteredFieldIds(rules), [rules]);

  // Clique no funil de uma coluna: abre o popover de Filtros destacando as
  // condições daquele campo. REVELA, não cria — ver o comentário de
  // `highlightFieldId` no RuleBuilder para o porquê.
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [highlightFieldId, setHighlightFieldId] = useState<string | null>(null);
  const handleRevealField = useCallback((fieldId: string) => {
    setHighlightFieldId(fieldId);
    setFiltersOpen(true);
  }, []);
  const handleFiltersOpenChange = useCallback((open: boolean) => {
    setFiltersOpen(open);
    if (!open) setHighlightFieldId(null);
  }, []);
  const restrictiveConditionCount = useMemo(() => countRestrictiveConditions(rules), [rules]);

  const [sorting, setSorting] = useState<SortingState>([{ id: "spend", desc: true }]);

  const [globalFilter, setGlobalFilter] = useState(() => loadGlobalFilter(initialTab));
  // Versão deferida para alimentar filtragem/médias pesadas; o input usa o valor urgente
  // para não perder caracteres durante digitação rápida.
  const deferredGlobalFilter = useDeferredValue(globalFilter);

  // Limpar seleção em lote quando o usuário filtra — evita "Pausar" atingir ads fora da vista.
  // Complementa o reset de handleTabChange (que cobre troca de aba). Functional update com
  // bailout: quando já está vazio (caso comum, ex: digitar na busca sem nada selecionado),
  // retorna a mesma ref → React pula o re-render.
  useEffect(() => {
    setRowSelection((prev) => (Object.keys(prev).length === 0 ? prev : {}));
  }, [rules, globalFilter]);

  // Estado para gerenciar o tamanho das colunas
  const [columnSizing, setColumnSizing] = useState<ColumnSizingState>({});

  // Refs para evitar recriação das colunas durante mudanças de filtros (performance optimization)
  // Campos citados por alguma condição restritiva — é o que acende o funil no
  // header. Substitui o antigo `columnFiltersRef`: a folha cita um CAMPO, não uma
  // coluna, e num OU cruzando colunas o funil acende nas duas (ver managerRules).
  const filteredFieldIdsRef = useRef<Set<string>>(new Set());
  const globalFilterRef = useRef<string>("");

  // Se o usuário ocultar colunas, remover filters/sorting dessas colunas para evitar estado "invisível"
  useEffect(() => {
    const enabledColumns = new Set<ManagerColumnType>();
    for (const col of activeColumns) {
      if (isColumnEnabled(col)) enabledColumns.add(col);
    }

    // Regra: soltar condições de colunas que saíram de vista, para não deixar
    // filtro invisível encolhendo a tabela sem explicação (`isManagerRuleFieldVisible`).
    setRules((prev) => pruneRulesForVisibleFields(prev, (fieldId) => isManagerRuleFieldVisible(fieldId, enabledColumns)));

    // Sorting: manter apenas sorting de colunas visíveis; se ficar vazio, escolher fallback visível
    // status é coluna fixa (não está em activeColumns) nas abas individual / por-conjunto / por-campanha
    setSorting((prev) => {
      const filtered = prev.filter((s) => s.id === "ad_name" || s.id === "status" || enabledColumns.has(s.id as ManagerColumnType));
      if (filtered.length > 0) return filtered;

      const fallbackOrder: Array<{ id: ManagerColumnType; desc: boolean }> = [
        { id: "spend", desc: true },
        { id: "results", desc: true },
        { id: "hook", desc: true },
        { id: "ctr", desc: true },
        { id: "website_ctr", desc: true },
        { id: "connect_rate", desc: true },
        { id: "page_conv", desc: true },
        { id: "cpm", desc: true },
        { id: "cpr", desc: false },
        { id: "cpmql", desc: false },
        { id: "mqls", desc: true },
      ];
      const next = fallbackOrder.find((c) => enabledColumns.has(c.id));
      return next ? [{ id: next.id, desc: next.desc }] : [{ id: "spend", desc: true }];
    });
  }, [activeColumns, isColumnEnabled]);

  // Salvar filtros no sessionStorage sempre que mudarem (debounced para reduzir I/O)
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (hydratingTabRef.current === currentTab) return;
    debouncedStorage.setItem(getManagerRulesStorageKey(currentTab), JSON.stringify(rules));
  }, [rules, currentTab, debouncedStorage]);

  // Salvar globalFilter no sessionStorage sempre que mudar (debounced para reduzir I/O)
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (hydratingTabRef.current === currentTab) return;
    debouncedStorage.setItem(getGlobalFilterStorageKey(currentTab), globalFilter);
  }, [globalFilter, currentTab, debouncedStorage]);

  // Rehidratar filtros e busca ao trocar de aba (persistência por aba)
  useEffect(() => {
    hydratingTabRef.current = currentTab;
    setRules(loadManagerRules(currentTab));
    setGlobalFilter(loadGlobalFilter(currentTab));
    // Fechar modal de drill ao trocar de tab — drill perde sentido em outra aba.
    drillCloseRef.current();
  }, [currentTab]);

  // Liberar persistência após hidratar o tab atual
  useEffect(() => {
    if (hydratingTabRef.current === currentTab) {
      hydratingTabRef.current = null;
    }
  }, [rules, globalFilter, currentTab]);

  // Aplicar o filtro de entrada (query params da URL: link do chat ou busca global).
  const initialRulesAppliedRef = useRef(false);
  useEffect(() => {
    if (!initialRules || isEmptyRuleTree(initialRules)) {
      initialRulesAppliedRef.current = false;
      return;
    }
    if (initialRulesAppliedRef.current) return;
    setRules(initialRules);
    // Coluna oculta poda a condição dela (`pruneRulesForVisibleFields`): o filtro que chega
    // liga as colunas que cita, senão "Hook > 20%" sumiria calado e a lista viria inteira.
    const wanted = [...getFilteredFieldIds(initialRules)].map((f) => (f === LEAD_MARGIN_STATUS_FIELD_ID ? "lead_margin" : f));
    setActiveColumns((prev) => {
      const missing = wanted.filter((f) => !isManagerRuleFieldVisible(f, prev) && isManagerRuleFieldVisible(f, new Set([f])));
      return missing.length ? new Set([...prev, ...(missing as ManagerColumnType[])]) : prev;
    });
    initialRulesAppliedRef.current = true;
  }, [initialRules, setActiveColumns]);

  // Os dados já vêm agregados do servidor quando pais; não re-agregar aqui
  // Aplicar filtro de busca pelo nome do anúncio
  const data = useMemo(() => (Array.isArray(adsEffective) ? adsEffective : []), [adsEffective]);

  // Procedência (pack/conta): alimenta as colunas opcionais Pack/Conta e o header do modal de
  // detalhes. As contas são carregadas aqui porque o Manager precisa do NOME delas e não as
  // buscava — a query é cacheada e compartilha a queryKey com a /packs, sem request extra.
  useAdAccountsDb();
  const provenanceIndex = useProvenanceIndex();

  const formatCurrency = useFormatCurrency();
  const { mqlLeadscoreMin, divergent: mqlDivergent } = useMqlLeadscore();

  // Stable formatters using useCallback to prevent column recreation
  const formatPct = useCallback((v: number) => (v != null && !isNaN(v) ? `${Number(v).toFixed(2)}%` : "—"), []);
  // formatUsd agora usa formatCurrency diretamente dentro dos cells para reatividade



  // `computedAverages` representa a agregação local da tabela atual.
  // Quando `averagesOverride` existe, ele injeta a camada validada/alinhada ao backend
  // apenas para os headers globais, enquanto filtros continuam usando a agregação local.
  const computedAverages = useManagerAverages({
    ads: adsEffective,
    actionType,
    hasSheetIntegration,
    mqlLeadscoreMin,
    leadEconomicsByPack,
    customColumns,
  });

  const averages = useMemo(() => {
    if (averagesOverride) {
      // Verificar inconsistências para métricas que dependem de actionType
      if (actionType) {
        // Se o actionType está selecionado mas não há média do servidor, pode ser um problema
        if (averagesOverride.cpr === null && computedAverages.cpr !== null) {
          logger.warn(`[ManagerTable] CPR média não retornada pelo servidor para actionType "${actionType}", usando cálculo local.`, { actionType, availableConversionTypes });
        }
        if (averagesOverride.page_conv === null && computedAverages.page_conv !== null) {
          logger.warn(`[ManagerTable] Page Conv média não retornada pelo servidor para actionType "${actionType}", usando cálculo local.`, { actionType, availableConversionTypes });
        }
      }

      return {
        count: computedAverages.count,
        spend: computedAverages.spend,
        impressions: computedAverages.impressions,
        clicks: computedAverages.clicks,
        inline_link_clicks: computedAverages.inline_link_clicks,
        lpv: computedAverages.lpv,
        plays: computedAverages.plays,
        thruplays: computedAverages.thruplays,
        reach: computedAverages.reach,
        results: computedAverages.results,
        hook: averagesOverride.hook,
        hold_rate: averagesOverride.hold_rate ?? null,
        video_watched_p50: averagesOverride.video_watched_p50 ?? null,
        video_watched_p75: averagesOverride.video_watched_p75 ?? null,
        scroll_stop: averagesOverride.scroll_stop,
        frequency: computedAverages.frequency,
        ctr: averagesOverride.ctr,
        website_ctr: averagesOverride.website_ctr ?? computedAverages.website_ctr,
        connect_rate: averagesOverride.connect_rate,
        cpm: averagesOverride.cpm,
        // CPR e page_conv dependem do actionType, usar computedAverages como fallback se null
        // Mas logar quando isso acontecer para identificar problemas
        cpr: averagesOverride.cpr ?? computedAverages.cpr,
        cpc: computedAverages.cpc,
        cplc: computedAverages.cplc,
        page_conv: averagesOverride.page_conv ?? computedAverages.page_conv,
        // CPMQL, MQLs e Leadscore médio são calculados localmente e não vêm do servidor
        cpmql: computedAverages.cpmql,
        mqls: computedAverages.mqls,
        leadscore_avg: computedAverages.leadscore_avg,
        mql_rate: computedAverages.mql_rate,
        // 140: colunas vinculadas são sempre calculadas no cliente (o override do
        // backend não as conhece)
        custom: computedAverages.custom,
        sumSpend: computedAverages.sumSpend,
        sumImpressions: computedAverages.sumImpressions,
        sumClicks: computedAverages.sumClicks,
        sumReach: computedAverages.sumReach,
        sumLpv: computedAverages.sumLpv,
        sumPlays: computedAverages.sumPlays,
        sumThruplays: computedAverages.sumThruplays,
        sumResults: computedAverages.sumResults,
        sumMqls: computedAverages.sumMqls,
        // Economia do lead: só o cliente tem a economia de cada pack (D27) — o override
        // do backend não a conhece. Sem estas linhas, o cabeçalho ficava sem média.
        cpl_ceiling: computedAverages.cpl_ceiling,
        cpl_actual: computedAverages.cpl_actual,
        leads_scored: computedAverages.leads_scored,
        lead_margin: computedAverages.lead_margin,
        lead_margin_target: computedAverages.lead_margin_target,
        lead_economics_rows: computedAverages.lead_economics_rows,
      } as ManagerAverages;
    }
    return computedAverages;
  }, [computedAverages, averagesOverride, actionType, availableConversionTypes]);

  // Refs para armazenar as médias filtradas e função de formatação (para evitar dependência circular)
  const filteredAveragesRef = useRef<any>(null);
  const formatFilteredAverageRef = useRef<(metricId: string) => string>(() => "");

  // Idem para o agregado da SELEÇÃO — mesmo motivo (as colunas não podem depender de um
  // valor que muda a cada checkbox, senão o TanStack recria todas as colunas).
  const selectionAveragesRef = useRef<ManagerAverages | null>(null);
  const formatSelectionAverageRef = useRef<(metricId: string) => string>(() => "");

  const getRowKey = useCallback(
    (row: { original?: RankingsItem } | RankingsItem) => {
      const original = "original" in row ? row.original : row;
      if (!original) return "";
      const item = original as RankingsItem;
      if (groupByAdNameEffective) {
        return String(item.ad_name || item.ad_id);
      }
      if (currentTab === "por-campanha") {
        return String((item as any).campaign_id || item.unique_id || `${item.account_id}:${item.ad_id}`);
      }
      if (currentTab === "por-conjunto") {
        return String((item as any).adset_id || item.unique_id || `${item.account_id}:${item.ad_id}`);
      }
      return String(item.unique_id || `${item.account_id}:${item.ad_id}`);
    },
    [groupByAdNameEffective, currentTab],
  );

  // Funções estáveis para evitar recriação a cada render
  const handleSelectAd = useCallback((ad: RankingsItem) => {
    setSelectedAd(ad);
  }, []);

  const handleSelectAdset = useCallback((adset: React.SetStateAction<{ adsetId: string; adsetName?: string | null } | null>) => {
    setSelectedAdset(adset);
  }, []);

  const handleVisibleRowKeysChange = useCallback(
    (keys: string[]) => onVisibleGroupKeysChange?.(currentTab, keys),
    [onVisibleGroupKeysChange, currentTab],
  );

  // byKey Map: usado pelo MetricCell como fallback quando series não vêm do servidor.
  // Quando server series existem (caso padrão), retornamos Map vazio estável:
  // - MetricCell já acessa original.series diretamente (prioridade sobre byKey)
  // - Map vazio = referência estável = columns useMemo NÃO recria quando dados mudam
  // - Isso quebra a cascata: dados mudam → byKey estável → columns estáveis → table não reconstrói
  const { byKey } = useMemo(() => {
    if (!endDate) return { byKey: EMPTY_SERIES_MAP };
    if (adsEffective.length === 0) return { byKey: EMPTY_SERIES_MAP };
    const firstRow = (adsEffective as any)[0];
    if (firstRow && ('series_loading' in firstRow)) {
      return { byKey: EMPTY_SERIES_MAP };
    }
    return buildGroupedMetricBaseSeries(adsEffective as any, {
      groupBy: groupByAdNameEffective ? "ad_name" : "ad_id",
      actionType,
      endDate,
      dateField: "date",
      windowDays: 5,
    });
  }, [adsEffective, groupByAdNameEffective, actionType, endDate, getRowKey]);

  // Função helper para formatar a média de uma métrica
  const formatAverage = useMemo(
    () =>
      (metricId: string): string => {
        return formatManagerAverageValue(metricId as any, averages, { currencyFormatter: formatCurrency });
      },
    [averages, formatCurrency],
  );

  const { openSettings } = useSettingsModalStore();
  // A seleção existe nas abas individual (ad), por-conjunto (adset) e por-campanha (campaign).
  // A entidade alvo do bulk é derivada da aba; as chaves de rowSelection são o id dessa entidade.
  const bulkEntityType: AdEntityType =
    currentTab === "por-conjunto" ? "adset" : currentTab === "por-campanha" ? "campaign" : "ad";
  const { bulkPause, bulkActivate, isLoading: isBulkLoading } = useBulkEntityStatusControl(bulkEntityType, packCtxIds);

  const selectedIds = useMemo(() => Object.keys(rowSelection), [rowSelection]);
  const selectedCount = selectedIds.length;

  // Seleção vazia desliga o pin. Um só ponto cobre todas as saídas: troca de aba, mudança de
  // filtro (que já limpa a seleção), botão "Limpar", ou desmarcar o último checkbox na mão.
  // Sem isso o pin ficaria ligado e invisível, e voltaria a reordenar na próxima seleção.
  useEffect(() => {
    if (selectedCount === 0) setPinSelectionToTop(false);
  }, [selectedCount]);

  // Refs para valores que mudam frequentemente mas NÃO devem invalidar columns (evita recriação de colunas pelo TanStack Table)
  const averagesRef = useRef(averages);
  const formatAverageRef = useRef(formatAverage);
  const formatCurrencyRef = useRef(formatCurrency);
  const actionTypeRef = useRef(actionType);
  // Somas da coluna Orçamento (só existem nas abas de conjunto/campanha) — ref pelo mesmo
  // motivo das médias: mudam a cada filtro/checkbox e não podem recriar as colunas.
  const budgetTotalsRef = useRef<ManagerBudgetTotals>(EMPTY_MANAGER_BUDGET_TOTALS);
  // Âncora do último checkbox clicado sem shift — usada para seleção em intervalo (shift+click).
  const selectionAnchorRef = useRef<string | null>(null);

  const columns = useMemo<ColumnDef<Ad, any>[]>(() => {
    return createManagerTableColumns({
      t,
      columnHelper: columnHelper as any,
      activeColumns,
      groupByAdNameEffective,
      byKey,
      onOpenDrill: handleOpenDrill,
      selectedPackIds: packCtxIds,
      currentTab,
      getRowKey,
      endDate,
      cellMode,
      averagesRef,
      formatAverageRef,
      filteredAveragesRef,
      formatFilteredAverageRef,
      selectionAveragesRef,
      formatSelectionAverageRef,
      formatCurrencyRef,
      budgetTotalsRef,
      formatPct,
      viewMode,
      colorMetricValue,
      provenanceIndex,
      hasSheetIntegration,
      mqlLeadscoreMin,
      mqlDivergent,
      leadEconomicsByPack,
      hasLeadEconomics,
      customColumns,
      actionTypeRef,
      selectionAnchorRef,
      openSettings: openSettings as any,
      filteredFieldIdsRef,
      onRevealField: handleRevealField,
      globalFilterRef,
      ruleContext: { actionType, mqlLeadscoreMin, leadEconomicsByPack, names },
    });
  }, [t, activeColumns, groupByAdNameEffective, byKey, endDate, cellMode, formatPct, viewMode, colorMetricValue, provenanceIndex, hasSheetIntegration, mqlLeadscoreMin, mqlDivergent, leadEconomicsByPack, hasLeadEconomics, customColumns, getRowKey, handleRevealField, currentTab, openSettings, actionType, handleOpenDrill, packCtxIds, names]);

  // Handler que garante que sempre haja pelo menos uma ordenação
  const handleSortingChange = useCallback((updater: SortingState | ((old: SortingState) => SortingState)) => {
    setSorting((old) => {
      const newSorting = typeof updater === "function" ? updater(old) : updater;
      // Se o array de sorting ficar vazio, restaurar para o padrão (spend desc)
      if (!newSorting || newSorting.length === 0) {
        return [{ id: "spend", desc: true }];
      }
      return newSorting;
    });
  }, []);

  // UMA entrada sintética em vez de uma por coluna.
  //
  // POR QUE PASSAR PELO TANSTACK EM VEZ DE PRÉ-FILTRAR `data`
  //   Pré-filtrar seria mais direto, mas `getFilteredRowModel()` é o que alimenta
  //   a média filtrada do header, a seleção em massa e o virtualizador. Se a
  //   filtragem acontecesse antes, o modelo filtrado seria sempre igual ao
  //   completo e a média filtrada nunca apareceria. Uma coluna só (`__rules`)
  //   mantém a semântica do TanStack intacta com um ponto de avaliação único.
  const ruleFilterValue = useMemo(
    () => ({ rules, search: deferredGlobalFilter.trim() }),
    [rules, deferredGlobalFilter],
  );

  const tableColumnFilters = useMemo(() => {
    const semRegra = isEmptyRuleTree(rules);
    const semBusca = ruleFilterValue.search === "";
    if (semRegra && semBusca) return EMPTY_FILTERS;
    return [{ id: MANAGER_RULES_COLUMN_ID, value: ruleFilterValue }];
  }, [rules, ruleFilterValue]);

  // Ordem das colunas para a tabela. As fixas (seleção, status, nome, orçamento, filtros ocultos) mantêm
  // a ordem em que foram declaradas; as de métrica seguem a ordem escolhida pelo usuário. Ids ausentes
  // desta lista iriam parar no fim da tabela — por isso ela precisa cobrir TODAS as colunas montadas.
  const tableColumnOrder = useMemo(() => {
    const metricIds = new Set<string>(MANAGER_COLUMN_RENDER_ORDER);
    const builtIds = columns.map((column) => (column.id ?? (column as { accessorKey?: string }).accessorKey) as string | undefined).filter((id): id is string => !!id);
    const fixedIds = builtIds.filter((id) => !metricIds.has(id));
    const builtIdSet = new Set(builtIds);
    const metricIdsInUserOrder = columnOrder.filter((id) => builtIdSet.has(id));
    return [...fixedIds, ...metricIdsInUserOrder];
  }, [columns, columnOrder]);

  const table = useReactTable({
    data,
    columns,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    enableSorting: true,
    enableColumnFilters: true,
    // Seleção em todas as abas. Nas abas de entidade (individual/por-conjunto/por-campanha) ela
    // alimenta pausar/ativar — entidades arquivadas/deletadas ficam fora (gasto histórico, não ação).
    // Na aba Criativos (por-anuncio, chave = ad_name) ela alimenta o COMPARTILHAMENTO — grupos
    // pausados/arquivados também são compartilháveis (métricas históricas), então não há exclusão.
    enableRowSelection: (row) => {
      const r = row.original as any;
      if (currentTab === "por-anuncio") return !!r.ad_name;
      if (isTerminalEntityStatus(r?.effective_status)) return false;
      if (currentTab === "por-conjunto") return !!r.adset_id;
      if (currentTab === "por-campanha") return !!r.campaign_id;
      if (currentTab === "individual") return !!r.ad_id;
      return false;
    },
    columnResizeMode: "onEnd", // Atualiza apenas ao soltar o mouse (melhor performance)
    // Chave de seleção = id da entidade da aba (adset_id/campaign_id/ad_id; ad_name na aba
    // Criativos, onde a linha é o grupo). A seleção é resetada na troca de aba (handleTabChange),
    // então não há colisão de chaves entre abas.
    getRowId: (row) =>
      (currentTab === "por-conjunto"
        ? row.adset_id
        : currentTab === "por-campanha"
          ? row.campaign_id
          : currentTab === "por-anuncio"
            ? row.ad_name
            : row.ad_id) ?? "",
    state: {
      columnFilters: tableColumnFilters,
      sorting,
      columnSizing,
      rowSelection,
      columnOrder: tableColumnOrder,
      columnVisibility: {
        adset_name_filter: false,
        campaign_name_filter: false,
      },
    },
    onColumnFiltersChange: () => {}, // Fonte de verdade é FilterBar; não sobrescrever estado com formato agregado
    onSortingChange: handleSortingChange,
    onColumnSizingChange: setColumnSizing,
    onRowSelectionChange: setRowSelection,
    initialState: {
      sorting: [{ id: "spend", desc: true }],
    },
    defaultColumn: {
      size: 100,
      minSize: 80,
      sortDescFirst: true, // primeiro clique nas colunas de métrica = seta para baixo (desc)
    },
  });

  // Calcular médias dos dados filtrados (visíveis na tabela após aplicar filtros)
  const filteredAverages = useFilteredAverages({
    table: table as any,
    dataLength: data.length,
    columnFilters: tableColumnFilters,
    globalFilter: deferredGlobalFilter,
    actionType,
    hasSheetIntegration,
    mqlLeadscoreMin,
    leadEconomicsByPack,
    customColumns,
  });

  // Função helper para formatar a média filtrada de uma métrica
  const formatFilteredAverage = useMemo(
    () =>
      (metricId: string): string => {
        return formatManagerAverageValue(metricId as any, filteredAverages, { currencyFormatter: formatCurrency });
      },
    [filteredAverages, formatCurrency],
  );

  // Agregado das linhas selecionadas — o grupo de comparação que o usuário monta no clique,
  // sem precisar traduzir a seleção para um filtro por nome.
  const selectionAverages = useSelectionAverages({
    table: table as any,
    rowSelection,
    actionType,
    hasSheetIntegration,
    mqlLeadscoreMin,
    leadEconomicsByPack,
    customColumns,
  });

  const formatSelectionAverage = useMemo(
    () =>
      (metricId: string): string => {
        return formatManagerAverageValue(metricId as any, selectionAverages, { currencyFormatter: formatCurrency });
      },
    [selectionAverages, formatCurrency],
  );

  // Somas de orçamento do header. Só as abas de conjunto/campanha têm a coluna — nas demais
  // o cálculo nem roda. A base cobre a aba inteira (o par do "gasto total" do Spend); o
  // recorte segue a MESMA regra das médias: seleção ganha do filtro, e filtro que não filtra
  // nada (n === total) não vira segunda linha.
  const isBudgetTab = currentTab === "por-conjunto" || currentTab === "por-campanha";

  const baseBudgetTotals = useMemo(() => (isBudgetTab ? computeBudgetTotals(data) : null), [isBudgetTab, data]);

  const subsetBudgetTotals = useMemo<BudgetSubsetTotals | null>(() => {
    if (!isBudgetTab) return null;
    const selectedRows = table.getSelectedRowModel().rows;
    if (selectedRows.length > 0) {
      return {
        kind: "selection",
        count: selectedRows.length,
        totals: computeBudgetTotals(selectedRows.map((row) => row.original as RankingsItem)),
      };
    }
    const filteredRows = table.getFilteredRowModel().rows;
    if (filteredRows.length === 0 || filteredRows.length === data.length) return null;
    return {
      kind: "filter",
      count: filteredRows.length,
      totals: computeBudgetTotals(filteredRows.map((row) => row.original as RankingsItem)),
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- seleção/filtros são os gatilhos; `table` é instância estável
  }, [isBudgetTab, table, rowSelection, tableColumnFilters, deferredGlobalFilter, data]);

  // Atualizar refs sincronamente (antes do render) para que os headers leiam valores atualizados
  // Não usar useEffect aqui pois ele roda APÓS render, causando valores desatualizados nos headers
  filteredAveragesRef.current = filteredAverages;
  formatFilteredAverageRef.current = formatFilteredAverage;
  selectionAveragesRef.current = selectionAverages;
  formatSelectionAverageRef.current = formatSelectionAverage;
  filteredFieldIdsRef.current = filteredFieldIds;
  globalFilterRef.current = deferredGlobalFilter;
  averagesRef.current = averages;
  formatAverageRef.current = formatAverage;
  formatCurrencyRef.current = formatCurrency;
  actionTypeRef.current = actionType;
  budgetTotalsRef.current = { base: baseBudgetTotals, subset: subsetBudgetTotals };

  // Opções dos campos multi-seleção: saem do recorte carregado, não do universo —
  // oferecer pack que não está na tela produz filtro que zera a tabela e parece bug.
  const ruleDimensionOptions = useMemo(
    () =>
      buildRuleDimensionOptions(adsEffectiveRaw as RankingsItem[], {
        packNameById: provenanceIndex.packNameById,
        accountNameById: provenanceIndex.accountNameById,
        names,
      }),
    [adsEffectiveRaw, provenanceIndex, names],
  );

  // Modal de exportação (seleção de colunas + transcrições). A execução do CSV vive no dialog.
  const [isExportOpen, setIsExportOpen] = useState(false);

  // Mapeamento de colunas disponíveis para filtro
  // Opções do filtro de tags: só o vocabulário do usuário. "Sem tag" deixou de ser
  // uma opção-sentinela na lista e virou operador próprio (ver TAG_FILTER_OPERATORS).


  const searchBar = useMemo(() => {
    const placeholder =
      currentTab === "por-conjunto"
        ? t("search.adset")
        : currentTab === "por-campanha"
          ? t("search.campaign")
          : t("search.ad");
    return (
      <SearchInputWithClear
        value={globalFilter}
        onChange={setGlobalFilter}
        placeholder={placeholder}
        wrapperClassName="w-full md:max-w-[min(20rem,100%)] md:flex-shrink-0"
        inputClassName="bg-background rounded-none border-b border-r-0 border-l-0 border-t-0 border-border w-full focus-visible:border-b-primary focus-visible:ring-0 focus-visible:ring-offset-0"
      />
    );
  }, [currentTab, globalFilter, t]);

  const filterBarItemKind: ManagerItemKind = currentTab === "por-conjunto" ? "adsets" : currentTab === "por-campanha" ? "campaigns" : "ads";
  const filterBarFilteredCount = table.getFilteredRowModel().rows.length;

  // "7 de 23 abaixo da meta de margem", ao lado da contagem — só com uma das colunas da
  // economia ligada: sem elas, a frase apontaria para um número que não está na tela.
  // Sobre o que está na tela (a média filtrada, quando há filtro).
  const leadEconomicsRowsSummary = (filteredAverages ?? computedAverages).lead_economics_rows;
  const showsLeadEconomicsColumn =
    hasSheetIntegration && hasLeadEconomics && (activeColumns.has("lead_margin") || activeColumns.has("cpl_ceiling") || activeColumns.has("cpl_actual"));
  const belowTargetCount = leadEconomicsRowsSummary?.rowsBelowTarget ?? 0;
  const withMarginCount = leadEconomicsRowsSummary?.rowsWithMargin ?? 0;
  // O texto é um link: o clique liga (ou desliga) o filtro "Margem vs meta" com
  // essas linhas — uma condição comum, que aparece no "Filtros (N)".
  const belowTargetFilterOn = hasBelowTargetFilter(rules);
  const toggleBelowTargetFilter = useCallback(() => setRules(toggleManagerBelowTargetFilter), [setRules]);
  const leadEconomicsSummarySlot = useMemo(
    () =>
      showsLeadEconomicsColumn && (withMarginCount > 0 || belowTargetFilterOn) ? (
        // Link de texto na linha da contagem, como o "Limpar todos" dos filtros: um
        // botão de 40px quebraria a linha. Ligado, fica na cor de ação e sublinhado.
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                className={cn(
                  "whitespace-nowrap rounded-sm text-xs underline-offset-4 focus-inset focus-visible:outline-none",
                  belowTargetFilterOn ? "text-primary underline" : "text-muted-foreground underline decoration-dotted hover:text-foreground",
                )}
                aria-pressed={belowTargetFilterOn}
                onClick={toggleBelowTargetFilter}
              >
                {t("belowTarget.chip", { below: belowTargetCount, withMargin: withMarginCount })}
              </button>
            </TooltipTrigger>
            <TooltipContent side="bottom">
              <p className="text-xs">
                {belowTargetFilterOn
                  ? t("belowTarget.on")
                  : t("belowTarget.off")}
              </p>
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      ) : null,
    [showsLeadEconomicsColumn, belowTargetCount, withMarginCount, belowTargetFilterOn, toggleBelowTargetFilter, t],
  );

  const controls = useMemo(
    () => (
      <>
        <div className="flex flex-wrap items-stretch justify-start gap-3 md:justify-end">
          {/* Colunas: controle mais usado, permanece dedicado e fora do menu */}
          <div className="w-full sm:w-[190px]">
            <ManagerColumnFilter activeColumns={activeColumns} columnOrder={columnOrder} onToggleColumn={handleToggleColumn} onReorderColumns={handleReorderColumns} isColumnDisabled={(id) => !isColumnEnabled(id)} onSelectAll={handleSelectAllColumns} onDeselectAll={handleDeselectAllColumns} />
          </div>

          {/* Exibição: agrupa toggles de exibição e exportação (ações esporádicas) */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="picker" className="gap-2" aria-label={t("display.menuAria")}>
                <IconAdjustmentsHorizontal className="h-4 w-4" />
                <span className="hidden text-sm sm:inline">{t("display.menu")}</span>
                <IconChevronDown className="h-4 w-4 opacity-60" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-64">
              {/* Toggles de exibição: switch à esquerda, label à direita */}
              <div className="px-2 py-1.5" onKeyDown={(e) => e.stopPropagation()}>
                <ToggleSwitch
                  id="menu-compact"
                  checked={viewMode === "minimal"}
                  onCheckedChange={(v) => handleViewModeChange(v ? "minimal" : "detailed")}
                  label={t("display.compact")}
                  variant="minimal"
                  size="sm"
                  className="w-full justify-start"
                />
              </div>
              {/* Conteúdo das células: 3 posições no mesmo trilho — só o valor, variação
                  vs. média do pack, ou o sparkline dos últimos 5 dias. O label muda com a
                  posição e traz a linha de dica (antes não havia nenhuma pista na tela). */}
              <div className="px-2 py-1.5" onKeyDown={(e) => e.stopPropagation()}>
                <TriStateToggle
                  id="menu-cell-mode"
                  value={cellMode}
                  options={cellModeOptions}
                  onValueChange={(mode) => onCellModeChange?.(mode)}
                  ariaLabel={t("display.cellContent")}
                  className="w-full"
                />
              </div>
              <div className="px-2 py-1.5" onKeyDown={(e) => e.stopPropagation()}>
                <ToggleSwitch
                  id="menu-color-metrics"
                  checked={colorMetricValue}
                  onCheckedChange={handleColorMetricValueChange}
                  label={t("display.compareAverage")}
                  variant="minimal"
                  size="sm"
                  className="w-full justify-start"
                />
              </div>

              <DropdownMenuSeparator />
              <DropdownMenuItem icon={<IconDownload />} onClick={() => setIsExportOpen(true)}>
                {t("display.export")}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>

          {/* Fullscreen: ação espacial com feedback imediato, permanece fora do menu */}
          <TooltipProvider>
            <Tooltip>
              <TooltipTrigger asChild>
                <Button variant="outline" size="icon" onClick={() => setIsFullscreen((prev) => !prev)} aria-label={isFullscreen ? t("display.exitFullscreen") : t("display.fullscreen")} aria-pressed={isFullscreen}>
                  {isFullscreen ? <IconMinimize className="h-4 w-4" /> : <IconMaximize className="h-4 w-4" />}
                </Button>
              </TooltipTrigger>
              <TooltipContent>
                <p className="text-xs">{isFullscreen ? t("display.exitFullscreenEsc") : t("display.fullscreen")}</p>
              </TooltipContent>
            </Tooltip>
          </TooltipProvider>
        </div>
      </>
    ),
    [t, cellModeOptions, viewMode, handleViewModeChange, cellMode, onCellModeChange, colorMetricValue, handleColorMetricValueChange, activeColumns, columnOrder, handleToggleColumn, handleReorderColumns, handleSelectAllColumns, handleDeselectAllColumns, hasSheetIntegration, isFullscreen],
  );

  // ── Compartilhamento (aba Criativos): seleção/preset → dialog → link público /s/{token} ──
  const [shareRows, setShareRows] = useState<RankingsItem[] | null>(null);

  const openShareFromSelection = useCallback(() => {
    const selectedKeys = new Set(Object.keys(table.getState().rowSelection));
    // Ordem visual atual (pós-filtro/sort) define a ordem dos slides; selecionados
    // escondidos pelo filtro atual entram no fim (não são descartados em silêncio).
    const visibleSelected = table.getRowModel().rows.filter((r) => selectedKeys.has(r.id));
    const visibleIds = new Set(visibleSelected.map((r) => r.id));
    const hiddenSelected = table.getSelectedRowModel().rows.filter((r) => !visibleIds.has(r.id));
    const rows = [...visibleSelected, ...hiddenSelected].map((r) => r.original as RankingsItem);
    if (rows.length === 0) return;
    setShareRows(rows);
  }, [table]);

  const openShareFromPreset = useCallback(
    (metric: "spend" | "ctr") => {
      const rows = table.getRowModel().rows.map((r) => r.original as RankingsItem);
      const top = [...rows]
        .sort((a, b) => Number((b as any)[metric] ?? 0) - Number((a as any)[metric] ?? 0))
        .slice(0, 5);
      if (top.length === 0) {
        showInfo(t("share.none"));
        return;
      }
      setShareRows(top);
    },
    [table, t],
  );

  // Memoizado por referência — o FilterBar (React.memo) compara trailingSlot por ===.
  const shareMenu = useMemo(() => {
    if (currentTab !== "por-anuncio") return undefined;
    return (
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size="sm" className="gap-1.5 whitespace-nowrap">
            <IconShare2 className="h-4 w-4" />
            {t("share.button")}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem disabled={selectedCount === 0} onSelect={openShareFromSelection}>
            {t("share.selection", { count: selectedCount })}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => openShareFromPreset("spend")}>{t("share.topSpend")}</DropdownMenuItem>
          <DropdownMenuItem onSelect={() => openShareFromPreset("ctr")}>{t("share.topCtr")}</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    );
  }, [currentTab, selectedCount, openShareFromSelection, openShareFromPreset, t]);

  const tableContentProps = useMemo(
    () => ({
      table,
      isLoadingEffective,
      getRowKey,
      groupByAdNameEffective,
      currentTab,
      setSelectedAd: handleSelectAd,
      setSelectedAdset: handleSelectAdset,
      dateStart,
      dateStop,
      selectedPackIds,
      actionType,
      formatCurrency,
      formatPct,
      rules,
      setRules,
      globalFilter: deferredGlobalFilter,
      activeColumns,
      columnOrder,
      hasSheetIntegration,
      mqlLeadscoreMin,
      leadEconomicsByPack,
      sorting,
      rowSelection,
      pinSelectionToTop,
      dataLength: data.length,
      dataRef: data,
      cellMode,
      colorMetricValue,
      onVisibleRowKeysChange: handleVisibleRowKeysChange,
      // O erro é de `ads`: vale em toda aba que caiu nele (sem lista própria), não só em Criativos.
      isError: isError && adsEffectiveRaw === ads,
      onRetry,
      onOpenDrill: handleOpenDrill,
    }),
    [table, isLoadingEffective, isError, onRetry, ads, getRowKey, groupByAdNameEffective, currentTab, handleSelectAd, handleSelectAdset, dateStart, dateStop, selectedPackIds, actionType, formatCurrency, formatPct, rules, setRules, deferredGlobalFilter, activeColumns, columnOrder, hasSheetIntegration, mqlLeadscoreMin, leadEconomicsByPack, sorting, rowSelection, pinSelectionToTop, data, adsEffectiveRaw, cellMode, colorMetricValue, handleVisibleRowKeysChange, handleOpenDrill],
  );

  // Na aba Criativos a seleção existe para compartilhar, não para mexer em status — daí o
  // conjunto de ações (e o substantivo) mudarem conforme a aba.
  const isCreativesTab = currentTab === "por-anuncio";

  // A tag é do criativo: existe nas abas cuja linha tem um ad_name (Criativos e
  // Por anúncio), não nas de conjunto/campanha.
  const canBulkTag = currentTab === "por-anuncio" || currentTab === "individual";
  const [bulkTagOpen, setBulkTagOpen] = useState(false);

  // Deriva da seleção, não de rowSelection direto: a chave da linha nem sempre é
  // o ad_name, e a marcação precisa do nome do criativo.
  const bulkTagSelection = useMemo(() => {
    if (!canBulkTag) return [];
    const seen = new Set<string>();
    const out: { adName: string; tags: RankingsRowTag[]; packIds: string[] }[] = [];
    for (const row of table.getSelectedRowModel().rows) {
      const original = row.original as RankingsItem;
      const adName = String(original?.ad_name ?? original?.group_key ?? "").trim();
      if (!adName || seen.has(adName)) continue;
      seen.add(adName);
      out.push({ adName, tags: original.tags ?? [], packIds: original.pack_ids ?? [] });
    }
    return out;
  }, [canBulkTag, table, rowSelection, data]);

  // Orçamento mora no conjunto (ABO) ou na campanha (CBO): só essas abas ajustam em massa.
  const canBulkBudget = bulkEntityType === "adset" || bulkEntityType === "campaign";
  const openBulkBudgetForm = useBulkBudgetJobStore((s) => s.openForm);
  // O diálogo retrata a seleção no instante do clique: depois de aplicar, o cache muda os
  // valores das linhas e a tela de resultado não pode "andar" por baixo.
  const handleOpenBulkBudget = useCallback(() => {
    openBulkBudgetForm({
      entityType: bulkEntityType as "adset" | "campaign",
      rows: table.getSelectedRowModel().rows.map((row) => row.original as RankingsItem),
      packIds: packCtxIds,
      // A seleção virou lote: limpa ao aplicar (o diálogo mora no AppLayout, fora daqui).
      onStarted: () => setRowSelection({}),
    });
  }, [openBulkBudgetForm, bulkEntityType, table, packCtxIds]);

  const bulkActions = useMemo(
    () =>
      buildManagerBulkActions({
        t: tBulk,
        onPause: isCreativesTab ? undefined : () => { bulkPause(selectedIds); setRowSelection({}); },
        onActivate: isCreativesTab ? undefined : () => { bulkActivate(selectedIds); setRowSelection({}); },
        onShare: isCreativesTab ? openShareFromSelection : undefined,
        onTags: canBulkTag ? () => setBulkTagOpen(true) : undefined,
        onBudget: canBulkBudget ? handleOpenBulkBudget : undefined,
        onTogglePin: () => setPinSelectionToTop((prev) => !prev),
        isPinned: pinSelectionToTop,
      }),
    [tBulk, isCreativesTab, bulkPause, bulkActivate, openShareFromSelection, selectedIds, canBulkTag, canBulkBudget, handleOpenBulkBudget, pinSelectionToTop],
  );

  // Toolbar única compartilhada pelas 4 abas: busca (leadingSlot) + contagem + botão Filtros.
  // As ações em massa vivem na BulkActionsBar flutuante (base da tabela), fora do toolbar.
  const tableToolbar = (
    <FilterBar
      rules={rules}
      setRules={setRules}
      conditionCount={restrictiveConditionCount}
      ruleContext="manager"
      tab={currentTab}
      open={filtersOpen}
      onOpenChange={handleFiltersOpenChange}
      highlightFieldId={highlightFieldId}
      hasSheetIntegration={hasSheetIntegration}
      dimensionOptions={ruleDimensionOptions}
      serverTotal={serverTotal}
      filteredCount={filterBarFilteredCount}
      totalCount={adsEffectiveRaw.length}
      itemKind={filterBarItemKind}
      summarySlot={leadEconomicsSummarySlot}
      leadingSlot={searchBar}
      trailingSlot={shareMenu}
    />
  );

  return (
    // O escopo de pack alimenta as chamadas de tag: a tag vive no silo do pack
    // (migration 139), entao criar/marcar precisa dizer em qual pack acontece.
    <TagScopeProvider packIds={selectedPackIds}>
      {/* Em fullscreen, o wrapper vira overlay fixed acima do topbar/sidebar (z-sticky) e a tabela ganha a viewport inteira.
          `relative` ancora a BulkActionsBar flutuante na base da área da tabela. */}
      <div className={cn(isFullscreen ? "fixed inset-0 z-overlay flex flex-col overflow-hidden bg-background p-widget-default" : "relative flex min-h-0 min-w-0 flex-1 flex-col")}>
      <TabbedWorkspace
        value={currentTab}
        onValueChange={handleTabChange}
        variant="with-controls"
        tabs={managerTabs}
        controls={controls}
        tabsContainerClassName="flex-col items-stretch gap-3 md:flex-row md:items-center md:gap-4"
        tabsListClassName="w-full overflow-x-auto md:w-fit"
      >
        <TabbedContentItem value="individual" variant="with-controls">
          <TableWorkspace
            compact={viewMode === "detailed"}
            contentClassName={viewMode === "detailed" ? "pt-stack-compact" : undefined}
            toolbar={tableToolbar}
          >
            {/* key força remount na troca de modo (reset de scroll/virtualizador, como quando eram 2 componentes) */}
            <TableContent key={viewMode} variant={viewMode} {...tableContentProps} />
          </TableWorkspace>
        </TabbedContentItem>

        <TabbedContentItem value="por-anuncio" variant="with-controls">
          <TableWorkspace
            compact={viewMode === "detailed"}
            contentClassName={viewMode === "detailed" ? "pt-stack-compact" : undefined}
            toolbar={tableToolbar}
          >
            {/* key força remount na troca de modo (reset de scroll/virtualizador, como quando eram 2 componentes) */}
            <TableContent key={viewMode} variant={viewMode} {...tableContentProps} />
          </TableWorkspace>
        </TabbedContentItem>

        <TabbedContentItem value="por-conjunto" variant="with-controls">
          <TableWorkspace
            compact={viewMode === "detailed"}
            contentClassName={viewMode === "detailed" ? "pt-stack-compact" : undefined}
            toolbar={tableToolbar}
          >
            {/* key força remount na troca de modo (reset de scroll/virtualizador, como quando eram 2 componentes) */}
            <TableContent key={viewMode} variant={viewMode} {...tableContentProps} />
          </TableWorkspace>
        </TabbedContentItem>

        <TabbedContentItem value="por-campanha" variant="with-controls">
          <TableWorkspace
            compact={viewMode === "detailed"}
            contentClassName={viewMode === "detailed" ? "pt-stack-compact" : undefined}
            toolbar={tableToolbar}
          >
            {/* key força remount na troca de modo (reset de scroll/virtualizador, como quando eram 2 componentes) */}
            <TableContent key={viewMode} variant={viewMode} {...tableContentProps} />
          </TableWorkspace>
        </TabbedContentItem>
      </TabbedWorkspace>

      {/* Ações em massa flutuantes — perto das linhas selecionadas, sem disputar o toolbar.
          Na aba Criativos a seleção alimenta compartilhar (sem pausar/ativar — não há entidade única). */}
      <BulkActionsBar
        selectedCount={selectedCount}
        totalCount={table.getRowModel().rows.length}
        isLoading={isBulkLoading}
        allSelected={table.getIsAllPageRowsSelected()}
        entityKind={isCreativesTab ? "creative" : bulkEntityType}
        actions={bulkActions}
        onToggleAll={(checked) => table.toggleAllPageRowsSelected(checked)}
        onClear={() => setRowSelection({})}
      />

      <BulkTagDialog
        open={bulkTagOpen}
        onOpenChange={setBulkTagOpen}
        selection={bulkTagSelection}
        onApplied={() => setRowSelection({})}
      />

      </div>

      {/* Drill Modal — substitui a expansão inline (campanha → conjuntos → anúncios) */}
      <ManagerDrillModal
        dateStart={dateStart}
        dateStop={dateStop}
        selectedPackIds={selectedPackIds}
        actionType={actionType}
        formatCurrency={formatCurrency}
        formatPct={formatPct}
        activeColumns={activeColumns}
        columnOrder={columnOrder}
        hasSheetIntegration={hasSheetIntegration}
        mqlLeadscoreMin={mqlLeadscoreMin}
        onSelectAd={handleSelectAd}
      />

      {/* Details Dialog */}
      <AppDialog isOpen={!!selectedAd} onClose={() => setSelectedAd(null)} title={t("dialogs.adDetails")} size="5xl" padding="md" className="flex h-[90dvh] min-h-0 flex-col overflow-hidden" bodyClassName="flex min-h-0 flex-1 flex-col">
        {selectedAd && <AdDetailsDialog ad={selectedAd} groupByAdName={groupByAdNameEffective} dateStart={dateStart} dateStop={dateStop} actionType={actionType} packIds={selectedPackIds} availableConversionTypes={availableConversionTypes} averages={averages} />}
      </AppDialog>

      {/* Adset Details Dialog */}
      <AppDialog isOpen={!!selectedAdset} onClose={() => setSelectedAdset(null)} title={t("dialogs.adsetDetails")} size="4xl" padding="md">
        {selectedAdset && <AdsetDetailsDialog adsetId={selectedAdset.adsetId} adsetName={selectedAdset.adsetName} dateStart={dateStart} dateStop={dateStop} actionType={actionType} packIds={selectedPackIds} />}
      </AppDialog>

      {/* Export Dialog — seleção de colunas + transcrições */}
      <ManagerExportDialog
        isOpen={isExportOpen}
        onClose={() => setIsExportOpen(false)}
        table={table}
        activeColumns={activeColumns}
        columnOrder={columnOrder}
        hasSheetIntegration={hasSheetIntegration}
        currentTab={currentTab}
        dateStart={dateStart}
        dateStop={dateStop}
        metricContext={{ actionType, mqlLeadscoreMin, leadEconomicsByPack }}
        hasLeadEconomics={hasLeadEconomics}
        packIds={packCtxIds}
        customColumns={customColumns}
      />

      {/* Share Dialog — link público de criativos em stories (aba Criativos) */}
      <ShareCreateDialog
        isOpen={shareRows !== null}
        onClose={() => setShareRows(null)}
        rows={shareRows ?? []}
        dateStart={dateStart ?? ""}
        dateStop={dateStop ?? ""}
        actionType={actionType}
        mqlLeadscoreMin={mqlLeadscoreMin}
        leadEconomicsByPack={leadEconomicsByPack}
        averages={averages}
        packIds={packCtxIds}
      />
    </TagScopeProvider>
  );
}
