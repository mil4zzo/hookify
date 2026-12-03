import type { MetricQualityTone } from "@/lib/utils/metricQuality";
import { getMetricNumericValueOrNull, type MetricValueContext, type MetricValueSource } from "./calculations";
import { getCustomTopValue, isCustomColumnKey, parseCustomColumnKey } from "./customColumns";
import { getActiveCustomColumn } from "./customColumnsRegistry";
import { isColorlessMetricKey, METRIC_DEFINITIONS, type MetricFormatKind } from "./definitions";
import { formatMetricValueByKind } from "./formatMetricValueCore";
import type { ManagerAverages, ManagerMetricKey } from "./manager";

export interface ManagerMetricTrendPresentation {
  useTrendMode: boolean;
  packAverage: number | null;
  inverseColors: boolean;
  /** Sem comparação com a média: nem número nem barras ganham cor de qualidade. */
  colorless: boolean;
}

export interface ManagerMetricDeltaPresentation {
  kind: "hidden" | "text";
  text?: string;
  tone?: MetricQualityTone;
}

export type ManagerChildSortColumn = ManagerMetricKey | "status" | "ad_id" | "adset_name" | `custom:${string}`;
export type ManagerSortDirection = "asc" | "desc";

export interface GetManagerMetricPresentationOptions extends MetricValueContext {
  hasSheetIntegration?: boolean;
  currencyFormatter?: (value: number) => string;
}

function isInverseManagerMetric(metric: ManagerMetricKey | string): boolean {
  // 140: coluna vinculada — polaridade da faceta (CPMQL de um leadscore é "menor é melhor").
  if (isCustomColumnKey(metric)) return getActiveCustomColumn(metric)?.polarity === "lower";
  return METRIC_DEFINITIONS[metric as ManagerMetricKey]?.polarity === "lower";
}

function requiresSheetIntegration(metric: ManagerMetricKey | string): boolean {
  if (isCustomColumnKey(metric)) return false; // a coluna só existe com o vínculo; o gate é outro
  return METRIC_DEFINITIONS[metric as ManagerMetricKey]?.requiresSheetIntegration === true;
}

function metricFormatKind(metric: ManagerMetricKey | string): MetricFormatKind {
  if (isCustomColumnKey(metric)) {
    const kind = getActiveCustomColumn(metric)?.formatKind;
    return kind && kind !== "text" ? kind : "decimal";
  }
  return METRIC_DEFINITIONS[metric as ManagerMetricKey]?.formatKind ?? "decimal";
}

/**
 * POR QUE UMA CÉLULA VAZIA PRECISA DE DOIS SÍMBOLOS
 *
 * Existem duas ausências diferentes numa tabela de anúncios, e tratá-las igual
 * confunde:
 *
 *   "não se aplica"  — hook num anúncio de IMAGEM. Não é zero, não vai mudar
 *                      amanhã, e é uma propriedade do criativo. A célula mostra
 *                      um ícone de imagem, e o sparkline nem é desenhado: não
 *                      existe série de retenção para um estático.
 *
 *   "sem dado"       — CPR sem nenhuma conversão, CPMQL sem MQL, CTR sem
 *                      impressão. A métrica CABE no anúncio, só não houve o que
 *                      medir no período — e pode haver amanhã. Fica o travessão,
 *                      com o sparkline como está hoje.
 *
 * Só entra no ramo "formato" quem tem certeza: `media_type === "image"`. Vídeo
 * sem entrega no período e formato desconhecido caem em "sem dado", que é a
 * resposta honesta — dizer "é imagem" sem saber seria inventar.
 *
 * Um criativo que mistura formatos chega como VÍDEO (a RPC dá precedência a vídeo
 * entre as variações do nome). Linha marcada imagem com plays é o play espúrio que a
 * Meta às vezes manda num estático: `getMetricNumericValueOrNull` já a devolve vazia, e
 * ela cai aqui em "formato" (2026-09-14).
 */
export type ManagerMetricEmptyKind = "format" | "missing";

export function getManagerMetricEmptyKind(
  source: MetricValueSource,
  metric: ManagerMetricKey,
  options: GetManagerMetricPresentationOptions = {},
): ManagerMetricEmptyKind | null {
  const value = getMetricNumericValueOrNull(source, metric, options);
  if (value != null && Number.isFinite(value)) return null;

  const isVideoMetric = !isCustomColumnKey(metric) && METRIC_DEFINITIONS[metric]?.requiresVideo === true;
  const mediaType = (source as { media_type?: string | null }).media_type;
  if (isVideoMetric && mediaType === "image") return "format";

  return "missing";
}

function formatManagerMetricValueLocal(
  metric: ManagerMetricKey,
  value: number,
  options: { currencyFormatter?: (value: number) => string } = {},
): string {
  return formatMetricValueByKind(value, metricFormatKind(metric), options);
}

/** Média de referência de uma métrica — fixa no objeto, vinculada (140) em `custom`. */
function averageOf(averages: ManagerAverages, metric: ManagerMetricKey | string): number | null | undefined {
  if (isCustomColumnKey(metric)) return averages.custom?.[metric];
  return averages[metric as ManagerMetricKey] as number | null | undefined;
}

/**
 * Métricas que não medem qualidade: o volume (impressões, resultados, MQLs...) só reflete
 * quanto de verba o anúncio recebeu, e a frequência alta é fadiga, não acerto. Comparar
 * com a média pintaria de verde o anúncio que apenas gastou mais. O gasto fica de fora
 * porque tem modo próprio (tendência da série). A regra mora em `colorless` nas definições.
 */
export function isColorlessManagerMetric(metric: ManagerMetricKey | string): boolean {
  // 140: a faceta MQLs de uma coluna vinculada é soma, como `mqls`.
  if (isCustomColumnKey(metric)) return parseCustomColumnKey(metric)?.facet === "mqls";
  return isColorlessMetricKey(metric);
}

export function getManagerMetricTrendPresentation(
  metric: ManagerMetricKey,
  averages: ManagerAverages,
): ManagerMetricTrendPresentation {
  const useTrendMode = metric === "spend";
  const rawAverage = averageOf(averages, metric);
  const colorless = isColorlessManagerMetric(metric);
  const packAverage = useTrendMode || colorless || rawAverage == null || !Number.isFinite(rawAverage) ? null : rawAverage;

  return {
    useTrendMode,
    packAverage,
    inverseColors: isInverseManagerMetric(metric),
    colorless,
  };
}

export function getManagerMetricCurrentValue(
  source: MetricValueSource,
  metric: ManagerMetricKey,
  options: GetManagerMetricPresentationOptions = {},
): number | null {
  if (requiresSheetIntegration(metric) && !options.hasSheetIntegration) {
    return null;
  }

  return getMetricNumericValueOrNull(source, metric, options);
}

export function getManagerMetricDeltaPresentation(
  source: MetricValueSource,
  metric: ManagerMetricKey,
  averages: ManagerAverages,
  options: GetManagerMetricPresentationOptions = {},
): ManagerMetricDeltaPresentation {
  const avgValue = averageOf(averages, metric);
  if (avgValue == null || !Number.isFinite(avgValue)) {
    return { kind: "hidden" };
  }

  const currentValue = getManagerMetricCurrentValue(source, metric, options);
  if (currentValue == null || !Number.isFinite(currentValue)) {
    return { kind: "hidden" };
  }

  const inverse = isInverseManagerMetric(metric);

  if (avgValue === 0 && currentValue === 0) {
    return {
      kind: "text",
      text: "0%",
      tone: "muted-foreground",
    };
  }

  if (avgValue === 0 && currentValue !== 0) {
    return {
      kind: "text",
      text: "+∞",
      tone: inverse ? "destructive" : "success",
    };
  }

  let diffPercent: number;
  if (inverse) {
    diffPercent = ((avgValue - currentValue) / avgValue) * 100;
  } else {
    diffPercent = ((currentValue - avgValue) / avgValue) * 100;
  }

  const sign = inverse ? (diffPercent > 0 ? "-" : "+") : diffPercent > 0 ? "+" : "-";
  // Modo "média": só verde (melhora) / vermelho (piora) / cinza (empate) — sem a escala
  // de 5 tons (destructive/warning/attention/success/primary) usada em sparklines e cards.
  // diffPercent já embute a inversão de polaridade (CPR menor = diffPercent positivo).
  const tone: MetricQualityTone = diffPercent > 0 ? "success" : diffPercent < 0 ? "destructive" : "muted-foreground";

  return {
    kind: "text",
    text: `${sign}${Math.abs(diffPercent).toFixed(1)}%`,
    tone,
  };
}

export function formatManagerChildMetricValue(
  metric: ManagerMetricKey,
  source: MetricValueSource,
  options: GetManagerMetricPresentationOptions = {},
): string {
  const value = Number(getMetricNumericValueOrNull(source, metric, options) ?? 0);
  const formatOptions = { currencyFormatter: options.currencyFormatter };

  switch (metric) {
    case "cpr":
      return Number(source.results || 0) > 0 ? formatManagerMetricValueLocal(metric, value, formatOptions) : "—";
    case "cpc":
      return Number(source.clicks || 0) > 0 ? formatManagerMetricValueLocal(metric, value, formatOptions) : "—";
    case "cplc":
      return Number(source.inline_link_clicks || 0) > 0 ? formatManagerMetricValueLocal(metric, value, formatOptions) : "—";
    case "cpmql":
      return Number(source.mqls || 0) > 0 ? formatManagerMetricValueLocal(metric, value, formatOptions) : "—";
    case "page_conv":
      return Number(source.lpv || 0) > 0 ? formatManagerMetricValueLocal(metric, value, formatOptions) : "—";
    // Economia do lead e MQL: sem valor é "—", nunca 0 (o `?? 0` acima fabricaria "teto
    // R$ 0,00" e "0 MQLs" na linha sem corte de MQL).
    case "mqls":
    case "mql_rate":
    case "cpl_ceiling":
    case "cpl_actual":
    case "leads_scored":
    case "lead_margin": {
      const raw = getMetricNumericValueOrNull(source, metric, options);
      return raw == null ? "—" : formatManagerMetricValueLocal(metric, raw, formatOptions);
    }
    default:
      return formatManagerMetricValueLocal(metric, value, formatOptions);
  }
}

function isActiveStatus(status?: string | null): boolean {
  return status != null && String(status).toUpperCase() === "ACTIVE";
}

export function getManagerChildSortInitialDirection(column: string): ManagerSortDirection {
  return column === "status" || column === "ad_id" || column === "adset_name" ? "asc" : "desc";
}

export function compareManagerChildRows(
  a: MetricValueSource,
  b: MetricValueSource,
  column: ManagerChildSortColumn,
  direction: ManagerSortDirection,
): number {
  if (column === "status") {
    const activeA = isActiveStatus(a.effective_status as string | null | undefined);
    const activeB = isActiveStatus(b.effective_status as string | null | undefined);
    if (activeA === activeB) return 0;
    const comparison = activeA && !activeB ? -1 : 1;
    return direction === "asc" ? comparison : -comparison;
  }

  if (column === "ad_id" || column === "adset_name") {
    const aValue = String(a[column] || "");
    const bValue = String(b[column] || "");
    return direction === "asc" ? aValue.localeCompare(bValue) : bValue.localeCompare(aValue);
  }

  // 140: coluna vinculada não vive na linha computada — lê pelo histograma. Categoria
  // ordena pela fatia da resposta majoritária.
  if (isCustomColumnKey(column)) {
    const def = getActiveCustomColumn(column);
    const valueOf = (row: MetricValueSource): number => {
      if (!def) return 0;
      if (def.facet === "top") return getCustomTopValue(row as { custom_histograms?: Record<string, Record<string, number>> }, def)?.share ?? 0;
      return getMetricNumericValueOrNull(row, column) ?? 0;
    };
    const aValue = valueOf(a);
    const bValue = valueOf(b);
    return direction === "asc" ? aValue - bValue : bValue - aValue;
  }

  const aValue = Number(a[column] || 0);
  const bValue = Number(b[column] || 0);
  return direction === "asc" ? aValue - bValue : bValue - aValue;
}
