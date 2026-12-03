import { METRIC_DEFINITIONS, type MetricKey } from "./definitions";
import { translate } from "@/lib/i18n/translate";
import { formatMetricValueByKind } from "./formatMetricValueCore";
import { getMetricNumericValueOrNull, getResultsForActionType, type MetricValueContext, type MetricValueSource } from "./calculations";
import { computeMqlMetricsFromLeadscore, getLeadscoreRaw, rowMqlCut } from "@/lib/utils/mqlMetrics";
import { computeColumnLeadscoreFacets, isCustomColumnKey, mergeColumnHistograms, parseCustomColumnKey, type CustomColumnDef } from "./customColumns";
import { getActiveCustomColumn } from "./customColumnsRegistry";
import { histogramStats } from "@/lib/utils/customHistogram";
import { aggregateRowsLeadEconomics } from "@/lib/utils/leadEconomics";

export type ManagerMetricKey = Extract<
  MetricKey,
  | "spend"
  | "impressions"
  | "clicks"
  | "reach"
  | "frequency"
  | "results"
  | "mqls"
  | "cpr"
  | "cpc"
  | "cplc"
  | "cpmql"
  | "cpm"
  | "scroll_stop"
  | "hook"
  | "hold_rate"
  | "video_watched_p50"
  | "video_watched_p75"
  | "plays"
  | "thruplays"
  | "ctr"
  | "website_ctr"
  | "connect_rate"
  | "lpv"
  | "page_conv"
  | "leadscore_avg"
  | "mql_rate"
  | "cpl_ceiling"
  | "cpl_actual"
  | "leads_scored"
  | "lead_margin"
>;

export interface ManagerAverages {
  count: number;
  spend: number;
  impressions: number;
  clicks: number;
  inline_link_clicks: number;
  lpv: number;
  plays: number;
  thruplays: number;
  reach: number;
  results: number;
  hook: number | null;
  hold_rate: number | null;
  video_watched_p50: number | null;
  video_watched_p75: number | null;
  scroll_stop: number | null;
  frequency: number | null;
  ctr: number | null;
  website_ctr: number | null;
  connect_rate: number | null;
  cpm: number | null;
  cpr: number | null;
  cpc: number | null;
  cplc: number | null;
  page_conv: number | null;
  cpmql: number | null;
  mqls: number;
  leadscore_avg: number | null;
  mql_rate: number | null;
  sumSpend: number;
  sumImpressions: number;
  sumClicks: number;
  sumReach: number;
  sumLpv: number;
  sumPlays: number;
  sumThruplays: number;
  sumResults: number;
  sumMqls: number;
  /**
   * Economia do lead (D27): média do conjunto com a economia de CADA linha, ponderada
   * pelos leads com nota — ver `aggregateRowsLeadEconomics`. null = sem planilha, sem
   * cadastro nos packs selecionados, ou nenhuma linha com lead com nota.
   */
  cpl_ceiling: number | null;
  cpl_actual: number | null;
  /** SOMA dos leads com nota das linhas que entraram na média (não uma média). */
  leads_scored: number | null;
  lead_margin: number | null;
  /** Meta do conjunto (margem desejada ponderada pelo faturamento) — o tooltip da Margem. */
  lead_margin_target: number | null;
  /** Quem ficou de fora da média e quantos estão abaixo da meta. null = sem economia no contexto. */
  lead_economics_rows: {
    excludedMixed: number;
    excludedNoEconomics: number;
    excludedNoPeriodSplit: number;
    rowsWithMargin: number;
    rowsBelowTarget: number;
    leadsScored: number;
    lowSample: boolean;
  } | null;
  /**
   * 140: médias das colunas vinculadas, por chave `custom:<id>:<faceta>`. Mesma
   * ponderação do leadscore V1 (por contagem de leads); `mqls` é SOMA (como mqls);
   * `cpmql` = gasto total / MQLs totais; `mql_rate` = MQLs totais / leads totais.
   * Categoria não tem média. Ausente = nenhuma coluna vinculada pedida.
   */
  custom?: Record<string, number | null>;
}

const EMPTY_MANAGER_AVERAGES: ManagerAverages = {
  count: 0,
  spend: 0,
  impressions: 0,
  clicks: 0,
  inline_link_clicks: 0,
  lpv: 0,
  plays: 0,
  thruplays: 0,
  reach: 0,
  results: 0,
  hook: null,
  hold_rate: null,
  video_watched_p50: null,
  video_watched_p75: null,
  scroll_stop: null,
  frequency: null,
  ctr: null,
  website_ctr: null,
  connect_rate: null,
  cpm: null,
  cpr: null,
  cpc: null,
  cplc: null,
  page_conv: null,
  cpmql: null,
  mqls: 0,
  leadscore_avg: null,
  mql_rate: null,
  sumSpend: 0,
  sumImpressions: 0,
  sumClicks: 0,
  sumReach: 0,
  sumLpv: 0,
  sumPlays: 0,
  sumThruplays: 0,
  sumResults: 0,
  sumMqls: 0,
  cpl_ceiling: null,
  cpl_actual: null,
  leads_scored: null,
  lead_margin: null,
  lead_margin_target: null,
  lead_economics_rows: null,
};

export const MANAGER_METRIC_KEYS: readonly ManagerMetricKey[] = [
  "spend",
  "impressions",
  "clicks",
  "reach",
  "frequency",
  "results",
  "mqls",
  "cpr",
  "cpc",
  "cplc",
  "cpmql",
  "cpm",
  "scroll_stop",
  "hook",
  "hold_rate",
  "video_watched_p50",
  "video_watched_p75",
  "plays",
  "thruplays",
  "ctr",
  "website_ctr",
  "connect_rate",
  "lpv",
  "page_conv",
  "leadscore_avg",
  "mql_rate",
  "cpl_ceiling",
  "cpl_actual",
  "leads_scored",
  "lead_margin",
] as const;

// Métricas cujo header mostra a SOMA do pack (contagens), não a média por linha
const MANAGER_SUMMARY_METRICS = new Set<ManagerMetricKey>(["spend", "impressions", "clicks", "reach", "lpv", "plays", "thruplays", "results", "mqls"]);

const MANAGER_SUM_FIELD_BY_METRIC: Partial<Record<ManagerMetricKey, keyof ManagerAverages>> = {
  spend: "sumSpend",
  impressions: "sumImpressions",
  clicks: "sumClicks",
  reach: "sumReach",
  lpv: "sumLpv",
  plays: "sumPlays",
  thruplays: "sumThruplays",
  results: "sumResults",
  mqls: "sumMqls",
};

function getMetricDefinitionLocal(metricKey: string) {
  if (metricKey in METRIC_DEFINITIONS) {
    return METRIC_DEFINITIONS[metricKey as MetricKey];
  }

  return Object.values(METRIC_DEFINITIONS).find((definition) => definition.aliases?.includes(metricKey));
}

function getMetricDisplayLabelLocal(metricKey: string, options: { preferShortLabel?: boolean } = {}): string {
  const definition = getMetricDefinitionLocal(metricKey);
  if (!definition) return metricKey;
  if (options.preferShortLabel && definition.shortLabel) {
    return definition.shortLabel;
  }
  return definition.label;
}

export function isManagerSummaryMetric(metricKey: string): boolean {
  // 140: a faceta MQLs de uma coluna leadscore é soma, como `mqls`.
  if (isCustomColumnKey(metricKey)) return parseCustomColumnKey(metricKey)?.facet === "mqls";
  return MANAGER_SUMMARY_METRICS.has(metricKey as ManagerMetricKey);
}

export function isManagerPercentageMetric(metricKey: string): boolean {
  if (isCustomColumnKey(metricKey)) return parseCustomColumnKey(metricKey)?.facet === "mql_rate";
  const formatKind = getMetricDefinitionLocal(metricKey)?.formatKind;
  return formatKind === "ratioPercent" || formatKind === "rawPercent";
}

/**
 * Percentuais em escala 0-1 (ctr, hook, ...). O FilterBar divide o input do usuário
 * por 100 apenas para estes; métricas rawPercent (video_watched_p50/p75) já vivem
 * em escala 0-100 e comparam direto com o valor digitado.
 */
export function isManagerRatioPercentMetric(metricKey: string): boolean {
  if (isCustomColumnKey(metricKey)) return parseCustomColumnKey(metricKey)?.facet === "mql_rate";
  return getMetricDefinitionLocal(metricKey)?.formatKind === "ratioPercent";
}

export function getManagerMetricLabel(metricKey: string): string {
  if (isCustomColumnKey(metricKey)) {
    // Vínculo fora da seleção atual (ou excluído): a coluna nem é construída, mas um
    // rótulo honesto evita um cabeçalho com a chave crua onde a preferência ainda a cita.
    return getActiveCustomColumn(metricKey)?.label ?? translate("metrics.custom.deleted");
  }
  return getMetricDisplayLabelLocal(metricKey, { preferShortLabel: true });
}

export function formatManagerMetricValue(metricKey: string, value: number | null | undefined, options: { currencyFormatter?: (value: number) => string } = {}): string {
  if (value == null || !Number.isFinite(value)) {
    return "";
  }

  if (isCustomColumnKey(metricKey)) {
    const def = getActiveCustomColumn(metricKey);
    if (!def || def.formatKind === "text") return "—";
    return formatMetricValueByKind(value, def.formatKind, options);
  }

  const definition = getMetricDefinitionLocal(metricKey);
  if (!definition) {
    return "—";
  }

  return formatMetricValueByKind(value, definition.formatKind, options);
}

export function formatManagerAverageValue(metricKey: ManagerMetricKey | string, averages: ManagerAverages | null | undefined, options: { currencyFormatter?: (value: number) => string } = {}): string {
  if (!averages) {
    return "";
  }

  if (isCustomColumnKey(metricKey)) {
    return formatManagerMetricValue(metricKey, averages.custom?.[metricKey], options);
  }

  const sumField = MANAGER_SUM_FIELD_BY_METRIC[metricKey as ManagerMetricKey];
  if (sumField) {
    return formatManagerMetricValue(metricKey, averages[sumField] as number, options);
  }

  return formatManagerMetricValue(metricKey, averages[metricKey as ManagerMetricKey], options);
}

/**
 * 140: agregado das colunas vinculadas sobre as linhas dadas. Devolve `undefined`
 * quando não há coluna (o campo `custom` nem aparece no objeto de médias).
 */
export function computeCustomColumnAverages(
  rows: readonly MetricValueSource[],
  customColumns: ReadonlyArray<CustomColumnDef>,
): Record<string, number | null> | undefined {
  if (!customColumns.length) return undefined;
  const out: Record<string, number | null> = {};
  // Por coluna (grupo arquivo + cabeçalho): somas de gasto, leads, MQLs e (para
  // número) soma ponderada. Os MQLs de cada vínculo usam o corte do próprio pack.
  const defsByColumn = new Map<string, CustomColumnDef[]>();
  for (const def of customColumns) {
    const list = defsByColumn.get(def.columnId) ?? [];
    list.push(def);
    defsByColumn.set(def.columnId, list);
  }
  for (const defs of defsByColumn.values()) {
    const { kind, mappings } = defs[0];
    if (kind === "category") {
      for (const def of defs) out[def.key] = null;
      continue;
    }
    const acc = { spend: 0, n: 0, mqls: 0, weighted: 0, hasCut: true };
    // Um vínculo sem corte basta para não haver MQL honesto na coluna: corte nulo nunca vira 0.
    if (kind === "leadscore" && mappings.some((m) => m.config?.mql_min == null)) acc.hasCut = false;
    for (const row of rows) {
      const all = (row as { custom_histograms?: Record<string, Record<string, number>> }).custom_histograms;
      const spend = Number(row.spend ?? 0);
      if (kind === "leadscore") {
        const facets = computeColumnLeadscoreFacets(all, mappings, Number.isFinite(spend) ? spend : 0);
        if (!facets || facets.n === 0) continue;
        acc.n += facets.n;
        acc.weighted += (facets.avg ?? 0) * facets.n;
        acc.spend += Number.isFinite(spend) ? spend : 0;
        acc.mqls += facets.mqls ?? 0;
      } else {
        const stats = histogramStats(mergeColumnHistograms(all, mappings));
        if (!stats) continue;
        acc.n += stats.n;
        acc.weighted += stats.avg * stats.n;
      }
    }
    for (const def of defs) {
      switch (def.facet) {
        case "avg":
          out[def.key] = acc.n > 0 ? acc.weighted / acc.n : null;
          break;
        case "mqls":
          out[def.key] = acc.hasCut ? acc.mqls : null;
          break;
        case "mql_rate":
          out[def.key] = acc.hasCut && acc.n > 0 ? acc.mqls / acc.n : null;
          break;
        case "cpmql":
          out[def.key] = acc.hasCut && acc.mqls > 0 ? acc.spend / acc.mqls : null;
          break;
        default:
          out[def.key] = null;
      }
    }
  }
  return out;
}

function getWeightedMetricValue(source: MetricValueSource, metricKey: Extract<MetricKey, "hook" | "hold_rate" | "video_watched_p50" | "video_watched_p75" | "scroll_stop">): number | null {
  // Este atalho lê o campo cru; a regra "vídeo não se aplica a imagem" mora na leitura abaixo.
  if (metricKey === "scroll_stop" && source.media_type !== "image") {
    const explicitScrollStop = source.scroll_stop ?? source.scroll_stop_value ?? source.scroll_stop_rate;
    const explicitValue = explicitScrollStop == null ? null : Number(explicitScrollStop);
    if (Number.isFinite(explicitValue)) {
      return explicitValue! > 1 ? explicitValue! / 100 : explicitValue;
    }

    const curve = source.video_play_curve_actions;
    if (Array.isArray(curve) && curve.length > 1) {
      const curveValue = Number(curve[1] ?? 0);
      if (Number.isFinite(curveValue) && curveValue >= 0) {
        return curveValue > 1 ? curveValue / 100 : curveValue;
      }
    }
  }

  const value = getMetricNumericValueOrNull(source, metricKey);
  return value != null && Number.isFinite(value) ? value : null;
}

export interface ComputeManagerAveragesOptions extends MetricValueContext {
  hasSheetIntegration?: boolean;
  includeScrollStop?: boolean;
  /** 140: colunas vinculadas dos packs selecionados; ausente = sem `custom` no resultado. */
  customColumns?: ReadonlyArray<CustomColumnDef>;
}

export function computeManagerAverages(rows: MetricValueSource[], options: ComputeManagerAveragesOptions = {}): ManagerAverages {
  const { actionType, hasSheetIntegration = false, includeScrollStop = true, mqlLeadscoreMin = null, customColumns = [], leadEconomicsByPack = null } = options;

  if (!Array.isArray(rows) || rows.length === 0) {
    return EMPTY_MANAGER_AVERAGES;
  }

  const custom = computeCustomColumnAverages(rows, customColumns);
  // Sem planilha não há nota; sem o mapa, o chamador não tem a economia; e se nenhum pack
  // selecionado tem cadastro, as colunas nem existem — não vale percorrer as linhas
  // (três vezes por render: pack, filtro e seleção) só para concluir isso.
  const hasAnyEconomics = !!leadEconomicsByPack && Object.values(leadEconomicsByPack).some((config) => config !== null);
  const leadEconomics = hasSheetIntegration && hasAnyEconomics ? aggregateRowsLeadEconomics(rows, leadEconomicsByPack!) : null;

  let sumSpend = 0;
  let sumImpressions = 0;
  let sumClicks = 0;
  let sumInlineLinkClicks = 0;
  let sumLpv = 0;
  let sumPlays = 0;
  let sumThruplays = 0;
  let sumReach = 0;
  let sumResults = 0;
  let sumMqls = 0;
  // Só as linhas COM corte de MQL (cada uma tem o seu): a linha sem corte não tem MQL, e
  // o gasto e os leads dela não podem entrar no CPMQL e na % MQL do conjunto.
  let mqlSpend = 0;
  let mqlLeads = 0;

  let hookWeighted = 0;
  let hookWeight = 0;
  let holdRateWeighted = 0;
  let holdRateWeight = 0;
  let watched50Weighted = 0;
  let watched50Weight = 0;
  let watched75Weighted = 0;
  let watched75Weight = 0;
  let scrollStopWeighted = 0;
  let scrollStopWeight = 0;
  let leadscoreWeighted = 0;
  let leadscoreWeight = 0;

  for (const row of rows) {
    const spend = getMetricNumericValueOrNull(row, "spend") ?? 0;
    const impressions = getMetricNumericValueOrNull(row, "impressions") ?? 0;
    const clicks = getMetricNumericValueOrNull(row, "clicks") ?? 0;
    const inlineLinkClicks = Number(row.inline_link_clicks ?? 0);
    const lpv = getMetricNumericValueOrNull(row, "lpv") ?? 0;
    const plays = getMetricNumericValueOrNull(row, "plays") ?? 0;
    const thruplays = getMetricNumericValueOrNull(row, "thruplays") ?? 0;
    const reach = getMetricNumericValueOrNull(row, "reach") ?? 0;
    const results = getResultsForActionType(row, actionType) ?? 0;
    const weight = plays > 0 ? plays : 1;

    sumSpend += spend;
    sumImpressions += impressions;
    sumClicks += clicks;
    sumInlineLinkClicks += Number.isFinite(inlineLinkClicks) ? inlineLinkClicks : 0;
    sumLpv += lpv;
    sumPlays += plays;
    sumThruplays += thruplays;
    sumReach += reach;
    sumResults += results;

    const hook = getWeightedMetricValue(row, "hook");
    if (hook != null) {
      hookWeighted += hook * weight;
      hookWeight += weight;
    }

    const holdRate = getWeightedMetricValue(row, "hold_rate");
    if (holdRate != null) {
      holdRateWeighted += holdRate * weight;
      holdRateWeight += weight;
    }

    const watched50 = getWeightedMetricValue(row, "video_watched_p50");
    if (watched50 != null) {
      watched50Weighted += watched50 * weight;
      watched50Weight += weight;
    }

    const watched75 = getWeightedMetricValue(row, "video_watched_p75");
    if (watched75 != null) {
      watched75Weighted += watched75 * weight;
      watched75Weight += weight;
    }

    if (includeScrollStop) {
      const scrollStop = getWeightedMetricValue(row, "scroll_stop");
      if (scrollStop != null) {
        scrollStopWeighted += scrollStop * weight;
        scrollStopWeight += weight;
      }
    }

    if (hasSheetIntegration) {
      const mqls = getMetricNumericValueOrNull(row, "mqls", { mqlLeadscoreMin }) ?? 0;
      sumMqls += mqls;

      // Ponderado pelo número de leads (leadscoreValues.length), não por plays — leadscore
      // não tem relação com reprodução de vídeo, tem com volume de leads recebidos.
      const { leadscoreValues, leadscoreAvg } = computeMqlMetricsFromLeadscore({
        spend,
        leadscoreRaw: getLeadscoreRaw(row),
        mqlLeadscoreMin,
      });
      if (leadscoreValues.length > 0) {
        leadscoreWeighted += leadscoreAvg * leadscoreValues.length;
        leadscoreWeight += leadscoreValues.length;
      }
      if (rowMqlCut(row, mqlLeadscoreMin) !== null) {
        mqlSpend += spend;
        mqlLeads += leadscoreValues.length;
      }
    }
  }

  return {
    count: rows.length,
    spend: sumSpend / rows.length,
    impressions: sumImpressions / rows.length,
    clicks: sumClicks / rows.length,
    inline_link_clicks: sumInlineLinkClicks / rows.length,
    lpv: sumLpv / rows.length,
    plays: sumPlays / rows.length,
    thruplays: sumThruplays / rows.length,
    reach: sumReach / rows.length,
    results: sumResults / rows.length,
    hook: hookWeight > 0 ? hookWeighted / hookWeight : null,
    hold_rate: holdRateWeight > 0 ? holdRateWeighted / holdRateWeight : null,
    video_watched_p50: watched50Weight > 0 ? watched50Weighted / watched50Weight : null,
    video_watched_p75: watched75Weight > 0 ? watched75Weighted / watched75Weight : null,
    scroll_stop: includeScrollStop && scrollStopWeight > 0 ? scrollStopWeighted / scrollStopWeight : null,
    frequency: sumReach > 0 ? sumImpressions / sumReach : null,
    ctr: sumImpressions > 0 ? sumClicks / sumImpressions : null,
    website_ctr: sumImpressions > 0 ? sumInlineLinkClicks / sumImpressions : null,
    connect_rate: sumInlineLinkClicks > 0 ? sumLpv / sumInlineLinkClicks : null,
    cpm: sumImpressions > 0 ? (sumSpend * 1000) / sumImpressions : null,
    cpr: sumResults > 0 ? sumSpend / sumResults : null,
    cpc: sumClicks > 0 ? sumSpend / sumClicks : null,
    cplc: sumInlineLinkClicks > 0 ? sumSpend / sumInlineLinkClicks : null,
    page_conv: sumLpv > 0 ? sumResults / sumLpv : null,
    cpmql: hasSheetIntegration && sumMqls > 0 ? mqlSpend / sumMqls : null,
    mqls: hasSheetIntegration ? sumMqls / rows.length : 0,
    leadscore_avg: hasSheetIntegration && leadscoreWeight > 0 ? leadscoreWeighted / leadscoreWeight : null,
    // Taxa de qualificação do pack: MQLs sobre o TOTAL de leads. `leadscoreWeight` já é a
    // contagem de leads acumulada acima, então a média sai ponderada por volume (não é
    // média simples das taxas por linha, que daria peso igual a um ad de 2 e um de 200 leads).
    // Sem nenhuma linha com corte não há taxa (antes saía 0% fabricado).
    mql_rate: hasSheetIntegration && mqlLeads > 0 ? sumMqls / mqlLeads : null,
    sumSpend,
    sumImpressions,
    sumClicks,
    sumReach,
    sumLpv,
    sumPlays,
    sumThruplays,
    sumResults,
    sumMqls,
    cpl_ceiling: leadEconomics?.aggregate?.cplCeiling ?? null,
    cpl_actual: leadEconomics?.aggregate?.cplActual ?? null,
    leads_scored: leadEconomics?.aggregate?.leadsScored ?? null,
    lead_margin: leadEconomics?.aggregate?.margin ?? null,
    lead_margin_target: leadEconomics?.aggregate?.targetMargin ?? null,
    lead_economics_rows: leadEconomics
      ? {
          excludedMixed: leadEconomics.excludedMixed,
          excludedNoEconomics: leadEconomics.excludedNoEconomics,
          excludedNoPeriodSplit: leadEconomics.excludedNoPeriodSplit,
          rowsWithMargin: leadEconomics.rowsWithMargin,
          rowsBelowTarget: leadEconomics.rowsBelowTarget,
          leadsScored: leadEconomics.aggregate?.leadsScored ?? 0,
          lowSample: leadEconomics.aggregate?.lowSample ?? false,
        }
      : null,
    ...(custom ? { custom } : {}),
  };
}

export function buildManagerComputedRow<T extends MetricValueSource>(row: T, context: MetricValueContext = {}): T & {
  results: number;
  page_conv: number;
  cpr: number;
  cpm: number;
  cpc: number;
  cplc: number;
  website_ctr: number;
  /** null = a linha não tem corte de MQL (packs com cortes diferentes): "—", nunca 0. */
  mqls: number | null;
  cpmql: number | null;
  lpv: number;
  spend: number;
  impressions: number;
  clicks: number;
  inline_link_clicks: number;
  thruplays: number;
  frequency: number;
} {
  const spend = getMetricNumericValueOrNull(row, "spend", context) ?? 0;
  const impressions = getMetricNumericValueOrNull(row, "impressions", context) ?? 0;
  const clicks = getMetricNumericValueOrNull(row, "clicks", context) ?? 0;
  const thruplays = getMetricNumericValueOrNull(row, "thruplays", context) ?? 0;
  const frequency = getMetricNumericValueOrNull(row, "frequency", context) ?? 0;
  const inlineLinkClicks = Number(row.inline_link_clicks ?? 0) || 0;
  const lpv = getMetricNumericValueOrNull(row, "lpv", context) ?? 0;
  const results = getMetricNumericValueOrNull(row, "results", context) ?? 0;
  const pageConv = getMetricNumericValueOrNull(row, "page_conv", context) ?? 0;
  const cpr = getMetricNumericValueOrNull(row, "cpr", context) ?? 0;
  const cpm = getMetricNumericValueOrNull(row, "cpm", context) ?? 0;
  const cpc = getMetricNumericValueOrNull(row, "cpc", context) ?? 0;
  const cplc = getMetricNumericValueOrNull(row, "cplc", context) ?? 0;
  const websiteCtr = getMetricNumericValueOrNull(row, "website_ctr", context) ?? 0;
  // Sem `?? 0`: o MQL de quem não tem corte é indisponível, e um 0 gravado aqui seria
  // lido de volta como "dado do backend" (`source.mqls`) — "0 MQLs" no lugar de "—".
  const mqls = getMetricNumericValueOrNull(row, "mqls", context);
  const cpmql = getMetricNumericValueOrNull(row, "cpmql", context);

  return {
    ...row,
    results,
    page_conv: pageConv,
    cpr,
    cpm,
    cpc,
    cplc,
    website_ctr: websiteCtr,
    mqls,
    cpmql,
    lpv,
    spend,
    impressions,
    clicks,
    inline_link_clicks: inlineLinkClicks,
    thruplays,
    frequency,
  };
}
