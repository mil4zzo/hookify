import { computeMqlMetricsFromLeadscore, getLeadscoreRaw, rowMqlCut } from "@/lib/utils/mqlMetrics";
import { getCustomMetricValue, isCustomColumnKey } from "./customColumns";
import { getActiveCustomColumn } from "./customColumnsRegistry";
import { type MetricKey, METRIC_DEFINITIONS } from "./definitions";
import { getRowLeadEconomics, type LeadEconomicsByPack } from "@/lib/utils/leadEconomics";

type MetricKeyLike = MetricKey | string;

export interface MetricValueContext {
  actionType?: string;
  mqlLeadscoreMin?: number | null;
  /**
   * Economia do lead de cada pack selecionado (D27). CPL Max e Margem se
   * resolvem POR LINHA, pelos `pack_ids` dela — por isso o mapa, e não um cadastro
   * só. Ausente = o chamador não tem a economia; a métrica lê o valor pré-calculado
   * da linha, se houver (as filhas do Manager pré-calculam), senão fica sem dado.
   */
  leadEconomicsByPack?: LeadEconomicsByPack | null;
}

export type MetricValueSource = {
  [key: string]: any;
  score?: number | null;
  spend?: number | null;
  impressions?: number | null;
  clicks?: number | null;
  inline_link_clicks?: number | null;
  lpv?: number | null;
  reach?: number | null;
  ctr?: number | null;
  website_ctr?: number | null;
  connect_rate?: number | null;
  hook?: number | null;
  hold_rate?: number | null;
  scroll_stop?: number | null;
  video_watched_p50?: number | null;
  video_watched_p75?: number | null;
  cpm?: number | null;
  cpr?: number | null;
  cpc?: number | null;
  cplc?: number | null;
  cpmql?: number | null;
  page_conv?: number | null;
  mqls?: number | null;
  mql_count?: number | null;
  leadscore_avg?: number | null;
  mql_rate?: number | null;
  plays?: number | null;
  video_total_plays?: number | null;
  thruplays?: number | null;
  video_total_thruplays?: number | null;
  conversions?: Record<string, number> | null;
  leadscore_values?: unknown;
  leadscore_histogram?: unknown;
};

function toFiniteNumber(value: unknown): number | null {
  const numeric = typeof value === "number" ? value : Number(value);
  return Number.isFinite(numeric) ? numeric : null;
}

/**
 * A RPC fabrica 0 quando o divisor de uma razão é zero (`case when x > 0 then ... else
 * 0 end`), e o zero fabricado é indistinguível do real. Divisor PRESENTE e zero = "sem
 * dado"; divisor ausente (consulta que não o devolve) não é zero — o valor lido vale.
 * É a mesma regra que hook e CTR já seguiam; website_ctr, connect_rate, page_conv, cpm e
 * frequency não seguiam, e `connect_rate < 50%` trazia quem não teve clique no link.
 */
function hasZeroDenominator(value: unknown): boolean {
  if (value == null) return false;
  const denominator = toFiniteNumber(value);
  return denominator != null && denominator <= 0;
}

function resolveMetricKey(metricKey: MetricKeyLike): MetricKey | null {
  if (metricKey in METRIC_DEFINITIONS) {
    return metricKey as MetricKey;
  }

  const match = Object.values(METRIC_DEFINITIONS).find((definition) => definition.aliases?.includes(metricKey));
  return match?.key ?? null;
}

export function getResultsForActionType(source: MetricValueSource, actionType?: string): number | null {
  if (!actionType) return null;
  const conversions = source.conversions;
  if (!conversions || typeof conversions !== "object" || Array.isArray(conversions)) {
    return null;
  }

  const candidateKeys = [actionType];

  if (actionType.startsWith("conversion:") || actionType.startsWith("action:")) {
    candidateKeys.push(actionType.replace(/^(conversion|action):/, ""));
  } else {
    candidateKeys.push(`conversion:${actionType}`, `action:${actionType}`);
  }

  for (const candidateKey of candidateKeys) {
    const result = toFiniteNumber(conversions[candidateKey]);
    if (result != null) {
      return result;
    }
  }

  return 0;
}

export function getMetricNumericValueOrNull(source: MetricValueSource, metricKey: MetricKeyLike, context: MetricValueContext = {}): number | null {
  // 140: coluna vinculada da planilha (`custom:<id>:<faceta>`). A definição vem do
  // registro ativo (packs selecionados); chave fora do registro = sem dado, como uma
  // métrica desconhecida — nunca zero.
  if (isCustomColumnKey(metricKey)) {
    const def = getActiveCustomColumn(metricKey);
    return def ? getCustomMetricValue(source, def) : null;
  }

  const canonicalKey = resolveMetricKey(metricKey);
  if (!canonicalKey) return null;

  // Métrica de VÍDEO em anúncio de IMAGEM não se aplica — mesmo quando a Meta manda
  // plays espúrios (no laboratório, 58 de 971 imagens tinham plays, até 1.713; o ADNI90,
  // imagem com 1 play, vencia o ranking de hook com 100%). A exibição já tratava isso
  // (`getManagerMetricEmptyKind` → "format"); esta leitura alimenta filtros, critério de
  // validação, Boards e rankings, e não tratava. Mesma certeza exigida lá:
  // só `media_type === "image"` — formato desconhecido não é imagem.
  if (METRIC_DEFINITIONS[canonicalKey]?.requiresVideo && source.media_type === "image") return null;

  switch (canonicalKey) {
    case "score":
      return toFiniteNumber(source.score);
    // Contagens e valores brutos: zero é zero DE VERDADE, nunca "não se aplica".
    case "spend":
    case "impressions":
    case "clicks":
    case "lpv":
    case "reach": {
      return toFiniteNumber(source[canonicalKey]);
    }
    // Métricas de VÍDEO. A RPC fabrica 0 quando não há plays
    // (`case when plays > 0 then wsum / plays else 0 end`), e esse zero é
    // indistinguível do real: um anúncio de IMAGEM aparecia em "hook < 5%" como
    // se fosse um vídeo ruim. Sem plays, a métrica não existe — devolve null.
    case "hook":
    case "hold_rate":
    case "scroll_stop":
    case "video_watched_p50":
    case "video_watched_p75": {
      const value = toFiniteNumber(source[canonicalKey]);
      if (value == null) return null;
      const plays = toFiniteNumber(source.plays ?? source.video_total_plays);
      // `plays` ausente (aba/consulta que não o devolve) não é o mesmo que zero:
      // aí não dá para saber, e o valor lido continua valendo.
      if (plays != null && plays <= 0) return null;
      return value;
    }
    // Mesma lógica com o denominador de exibição.
    case "ctr": {
      const value = toFiniteNumber(source.ctr);
      if (value == null) return null;
      const impressions = toFiniteNumber(source.impressions);
      if (impressions != null && impressions <= 0) return null;
      return value;
    }
    case "plays": {
      return toFiniteNumber(source.plays ?? source.video_total_plays);
    }
    case "thruplays": {
      return toFiniteNumber(source.thruplays ?? source.video_total_thruplays);
    }
    case "results": {
      const fromActionType = getResultsForActionType(source, context.actionType);
      if (fromActionType != null) return fromActionType;
      // Fallback: use pre-computed source.results (set by buildManagerComputedRow when actionType was available)
      return toFiniteNumber(source.results);
    }
    case "website_ctr": {
      const fromBackend = toFiniteNumber(source.website_ctr);
      if (fromBackend != null) return hasZeroDenominator(source.impressions) ? null : fromBackend;

      const impressions = toFiniteNumber(source.impressions);
      const inlineLinkClicks = toFiniteNumber(source.inline_link_clicks);
      if (!impressions || impressions <= 0 || inlineLinkClicks == null) return null;
      return inlineLinkClicks / impressions;
    }
    case "connect_rate": {
      const fromBackend = toFiniteNumber(source.connect_rate);
      if (fromBackend != null) return hasZeroDenominator(source.inline_link_clicks) ? null : fromBackend;

      const lpv = toFiniteNumber(source.lpv);
      const inlineLinkClicks = toFiniteNumber(source.inline_link_clicks);
      if (lpv == null || !inlineLinkClicks || inlineLinkClicks <= 0) return null;
      return lpv / inlineLinkClicks;
    }
    case "page_conv": {
      const fromBackend = toFiniteNumber(source.page_conv);
      if (fromBackend != null) return hasZeroDenominator(source.lpv) ? null : fromBackend;

      const lpv = toFiniteNumber(source.lpv);
      const results = getResultsForActionType(source, context.actionType);
      if (!lpv || lpv <= 0 || results == null) return null;
      return results / lpv;
    }
    case "cpm": {
      const fromBackend = toFiniteNumber(source.cpm);
      if (fromBackend != null) return hasZeroDenominator(source.impressions) ? null : fromBackend;

      const spend = toFiniteNumber(source.spend);
      const impressions = toFiniteNumber(source.impressions);
      if (spend == null || !impressions || impressions <= 0) return null;
      return (spend * 1000) / impressions;
    }
    case "cpr": {
      const fromBackend = toFiniteNumber(source.cpr);
      if (fromBackend != null && fromBackend > 0) return fromBackend;

      const spend = toFiniteNumber(source.spend);
      const results = getResultsForActionType(source, context.actionType);
      if (spend == null || !results || results <= 0) return null;
      return spend / results;
    }
    case "cpc": {
      const fromBackend = toFiniteNumber(source.cpc);
      if (fromBackend != null && fromBackend > 0) return fromBackend;

      const spend = toFiniteNumber(source.spend);
      const clicks = toFiniteNumber(source.clicks);
      if (spend == null || !clicks || clicks <= 0) return null;
      return spend / clicks;
    }
    case "cplc": {
      const fromBackend = toFiniteNumber(source.cplc);
      if (fromBackend != null && fromBackend > 0) return fromBackend;

      const spend = toFiniteNumber(source.spend);
      const inlineLinkClicks = toFiniteNumber(source.inline_link_clicks);
      if (spend == null || !inlineLinkClicks || inlineLinkClicks <= 0) return null;
      return spend / inlineLinkClicks;
    }
    case "frequency": {
      const fromBackend = toFiniteNumber(source.frequency);
      if (fromBackend != null) return hasZeroDenominator(source.impressions) ? null : fromBackend;

      const impressions = toFiniteNumber(source.impressions);
      const reach = toFiniteNumber(source.reach);
      if (!impressions || impressions <= 0 || !reach || reach <= 0) return null;
      return impressions / reach;
    }
    case "mqls": {
      const fromBackend = toFiniteNumber(source.mqls ?? source.mql_count);
      if (fromBackend != null) return fromBackend;

      const { mqlCount } = computeMqlMetricsFromLeadscore({
        spend: toFiniteNumber(source.spend) ?? 0,
        leadscoreRaw: getLeadscoreRaw(source),
        // O corte da LINHA (carimbado pelo Manager), senão o da tela.
        mqlLeadscoreMin: rowMqlCut(source, context.mqlLeadscoreMin),
      });

      return Number.isFinite(mqlCount) ? mqlCount : null;
    }
    case "cpmql": {
      const fromBackend = toFiniteNumber(source.cpmql);
      if (fromBackend != null && fromBackend > 0) return fromBackend;

      const spend = toFiniteNumber(source.spend);
      const mqls = getMetricNumericValueOrNull(source, "mqls", context);
      if (spend == null || !mqls || mqls <= 0) return null;
      return spend / mqls;
    }
    case "leadscore_avg": {
      const { leadscoreValues, leadscoreAvg } = computeMqlMetricsFromLeadscore({
        spend: toFiniteNumber(source.spend) ?? 0,
        leadscoreRaw: getLeadscoreRaw(source),
        // O corte da LINHA (carimbado pelo Manager), senão o da tela.
        mqlLeadscoreMin: rowMqlCut(source, context.mqlLeadscoreMin),
      });
      return leadscoreValues.length > 0 ? leadscoreAvg : null;
    }
    case "mql_rate": {
      const fromBackend = toFiniteNumber(source.mql_rate);
      if (fromBackend != null) return fromBackend;

      // Taxa de qualificação: MQLs sobre o TOTAL de leads (denominador nunca é "não-MQLs").
      const { leadscoreValues, mqlCount } = computeMqlMetricsFromLeadscore({
        spend: toFiniteNumber(source.spend) ?? 0,
        leadscoreRaw: getLeadscoreRaw(source),
        // O corte da LINHA (carimbado pelo Manager), senão o da tela.
        mqlLeadscoreMin: rowMqlCut(source, context.mqlLeadscoreMin),
      });
      // Corte indefinido -> nao ha taxa de qualificacao para afirmar.
      if (mqlCount === null || leadscoreValues.length === 0) return null;
      return mqlCount / leadscoreValues.length;
    }
    case "cpl_ceiling":
    case "cpl_actual":
    case "leads_scored":
    case "lead_margin": {
      // Nunca um campo com o mesmo nome vindo da RPC: ela não conhece a economia. Com o
      // mapa, a conta é da linha; sem ele, só o valor que o próprio app pré-calculou.
      // (`toFiniteNumber(null)` daria 0: um "teto R$ 0" fabricado para quem não tem teto.)
      if (!context.leadEconomicsByPack) return source[canonicalKey] == null ? null : toFiniteNumber(source[canonicalKey]);
      const outcome = getRowLeadEconomics(source, context.leadEconomicsByPack);
      if (!outcome.result) return null;
      if (canonicalKey === "cpl_ceiling") return outcome.result.cplCeiling;
      if (canonicalKey === "cpl_actual") return outcome.result.cplActual;
      return canonicalKey === "leads_scored" ? outcome.result.leadsScored : outcome.result.margin;
    }
    default:
      return null;
  }
}

export function getMetricNumericValue(source: MetricValueSource, metricKey: MetricKeyLike, context: MetricValueContext = {}): number {
  return getMetricNumericValueOrNull(source, metricKey, context) ?? 0;
}

function toNumericSeries(series: unknown): Array<number | null> | undefined {
  if (!Array.isArray(series)) return undefined;
  return series.map((value) => {
    const numeric = toFiniteNumber(value);
    return numeric == null ? null : numeric;
  });
}

function divideSeries(numerator: Array<number | null>, denominator: Array<number | null>): Array<number | null> {
  return denominator.map((denominatorValue, index) => {
    const numeratorValue = numerator[index];
    if (numeratorValue == null || denominatorValue == null || denominatorValue <= 0) {
      return null;
    }
    return numeratorValue / denominatorValue;
  });
}

export function buildMetricSeriesFromSourceSeries(seriesData: Record<string, unknown> | undefined, metricKey: MetricKeyLike, context: MetricValueContext = {}): Array<number | null> | undefined {
  if (!seriesData) return undefined;

  const canonicalKey = resolveMetricKey(metricKey);
  if (!canonicalKey) return undefined;

  const directSeries = toNumericSeries(seriesData[canonicalKey] ?? seriesData[metricKey]);
  if (directSeries) {
    return directSeries;
  }

  switch (canonicalKey) {
    case "results": {
      if (!context.actionType || !Array.isArray(seriesData.conversions)) return undefined;
      return (seriesData.conversions as Array<Record<string, number>>).map((conversionMap) => {
        if (!conversionMap || typeof conversionMap !== "object" || Array.isArray(conversionMap)) {
          return null;
        }

        const result = getResultsForActionType({ conversions: conversionMap }, context.actionType);
        return result ?? 0;
      });
    }
    case "website_ctr": {
      const impressionsSeries = toNumericSeries(seriesData.impressions);
      const inlineLinkClicksSeries = toNumericSeries(seriesData.inline_link_clicks);
      if (!impressionsSeries || !inlineLinkClicksSeries) return undefined;
      return divideSeries(inlineLinkClicksSeries, impressionsSeries);
    }
    case "connect_rate": {
      const lpvSeries = toNumericSeries(seriesData.lpv);
      const inlineLinkClicksSeries = toNumericSeries(seriesData.inline_link_clicks);
      if (!lpvSeries || !inlineLinkClicksSeries) return undefined;
      return divideSeries(lpvSeries, inlineLinkClicksSeries);
    }
    case "page_conv": {
      const lpvSeries = toNumericSeries(seriesData.lpv);
      const resultsSeries = buildMetricSeriesFromSourceSeries(seriesData, "results", context);
      if (!lpvSeries || !resultsSeries) return undefined;
      return divideSeries(resultsSeries, lpvSeries);
    }
    case "cpr": {
      const spendSeries = toNumericSeries(seriesData.spend);
      const resultsSeries = buildMetricSeriesFromSourceSeries(seriesData, "results", context);
      if (!spendSeries || !resultsSeries) return undefined;
      return divideSeries(spendSeries, resultsSeries);
    }
    case "cpc": {
      const spendSeries = toNumericSeries(seriesData.spend);
      const clicksSeries = toNumericSeries(seriesData.clicks);
      if (!spendSeries || !clicksSeries) return undefined;
      return divideSeries(spendSeries, clicksSeries);
    }
    case "cplc": {
      const spendSeries = toNumericSeries(seriesData.spend);
      const inlineLinkClicksSeries = toNumericSeries(seriesData.inline_link_clicks);
      if (!spendSeries || !inlineLinkClicksSeries) return undefined;
      return divideSeries(spendSeries, inlineLinkClicksSeries);
    }
    case "cpm": {
      const spendSeries = toNumericSeries(seriesData.spend);
      const impressionsSeries = toNumericSeries(seriesData.impressions);
      if (!spendSeries || !impressionsSeries) return undefined;
      return impressionsSeries.map((impressionsValue, index) => {
        const spendValue = spendSeries[index];
        if (spendValue == null || impressionsValue == null || impressionsValue <= 0) {
          return null;
        }
        return (spendValue * 1000) / impressionsValue;
      });
    }
    case "frequency": {
      const impressionsSeries = toNumericSeries(seriesData.impressions);
      const reachSeries = toNumericSeries(seriesData.reach);
      if (!impressionsSeries || !reachSeries) return undefined;
      return divideSeries(impressionsSeries, reachSeries);
    }
    case "mqls": {
      const mqlsSeries = toNumericSeries(seriesData.mqls);
      if (mqlsSeries) return mqlsSeries;

      const leadscoreSeries = Array.isArray(seriesData.leadscore_values) ? seriesData.leadscore_values : undefined;
      const spendSeries = toNumericSeries(seriesData.spend);
      if (!leadscoreSeries || !spendSeries) return undefined;

      return leadscoreSeries.map((leadscoreRaw, index) => {
        const { mqlCount } = computeMqlMetricsFromLeadscore({
          spend: spendSeries[index] ?? 0,
          leadscoreRaw,
          mqlLeadscoreMin: context.mqlLeadscoreMin ?? null,
        });

        return Number.isFinite(mqlCount) ? mqlCount : null;
      });
    }
    case "cpmql": {
      const spendSeries = toNumericSeries(seriesData.spend);
      const mqlSeries = buildMetricSeriesFromSourceSeries(seriesData, "mqls", context);
      if (!spendSeries || !mqlSeries) return undefined;
      return divideSeries(spendSeries, mqlSeries);
    }
    case "leadscore_avg": {
      // Fallback quando o backend ainda não manda a série diária pronta (ver mqls acima):
      // seriesData.leadscore_values aqui é array-of-arrays (um array de leadscores por dia).
      const leadscoreSeries = Array.isArray(seriesData.leadscore_values) ? seriesData.leadscore_values : undefined;
      if (!leadscoreSeries) return undefined;

      return leadscoreSeries.map((leadscoreRaw) => {
        const { leadscoreValues, leadscoreAvg } = computeMqlMetricsFromLeadscore({
          spend: 0,
          leadscoreRaw,
          mqlLeadscoreMin: context.mqlLeadscoreMin ?? null,
        });
        return leadscoreValues.length > 0 ? leadscoreAvg : null;
      });
    }
    case "mql_rate": {
      // Fallback: o backend já manda `mql_rate` pronto (capturado no directSeries acima).
      // Aqui seriesData.leadscore_values é array-of-arrays (um array de leadscores por dia).
      const leadscoreSeries = Array.isArray(seriesData.leadscore_values) ? seriesData.leadscore_values : undefined;
      if (!leadscoreSeries) return undefined;

      return leadscoreSeries.map((leadscoreRaw) => {
        const { leadscoreValues, mqlCount } = computeMqlMetricsFromLeadscore({
          spend: 0,
          leadscoreRaw,
          mqlLeadscoreMin: context.mqlLeadscoreMin ?? null,
        });
        return mqlCount !== null && leadscoreValues.length > 0
          ? mqlCount / leadscoreValues.length
          : null;
      });
    }
    default:
      return undefined;
  }
}
