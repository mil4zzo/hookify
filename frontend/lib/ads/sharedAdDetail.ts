import { useMemo } from "react";
import { useAdCreative, useAdNameDetails, useAdPerformanceRetention, useVideoSource } from "@/lib/api/hooks";
import type { AdCreativeResponse, FacebookVideoSource, RankingsItem, RankingsRetentionResponse } from "@/lib/api/schemas";
import { buildMetricSeriesFromSourceSeries, getMetricNumericValueOrNull } from "@/lib/metrics";
import { useFilters } from "@/lib/hooks/useFilters";
import { useMqlLeadscore } from "@/lib/hooks/useMqlLeadscore";
import { computeMqlMetricsFromLeadscore, getLeadscoreRaw, hasLeadscoreData, rowMqlCut } from "@/lib/utils/mqlMetrics";
import { getAdThumbnail } from "@/lib/utils/thumbnailFallback";
import { getRowLeadEconomics, type LeadEconomicsByPack, type RowLeadEconomicsOutcome } from "@/lib/utils/leadEconomics";
import { extractActorIdFromCreative, extractInstagramMediaId, normalizeMediaType, resolvePrimaryVideoId } from "@/lib/ads/mediaDetection";

type SharedMetricSource = RankingsItem & Record<string, any>;

export interface SharedAdDetailModel {
  source: SharedMetricSource;
  thumbnailUrl: string | null;
  videoSourceUrl: string | null;
  videoId: string | null;
  igMediaId: string | null;
  mediaType: "video" | "image" | "unknown" | null;
  actorId: string | null;
  videoOwnerPageId: string | null;
  retentionSeries: number[];
  scrollStop: number;
  videoWatchedP50: number | undefined;
  results: number | null;
  cpr: number | null;
  cpc: number | null;
  cpm: number | null;
  ctr: number | null;
  websiteCtr: number | null;
  connectRate: number | null;
  hook: number | null;
  holdRate: number | null;
  pageConv: number | null;
  /** null = corte de leadscore nao definido no pack. */
  mqlCount: number | null;
  cpmql: number | null;
  hasCpr: boolean;
  hasCpc: boolean;
  hasSheetIntegration: boolean;
  series: Record<string, any> | null;
}

export interface BuildSharedAdDetailModelParams {
  baseAd: RankingsItem;
  detailAd?: Partial<SharedMetricSource> | null;
  retentionFallback?: RankingsRetentionResponse | null;
  creativeData?: AdCreativeResponse | null;
  videoData?: FacebookVideoSource | null;
  actionType?: string;
  mqlLeadscoreMin?: number | null;
}

function toNumberOrNull(value: unknown): number | null {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) {
    return null;
  }

  return numeric;
}

function normalizeCurve(values: unknown): number[] {
  if (!Array.isArray(values) || values.length === 0) {
    return [];
  }

  return values.map((value) => Number(value || 0));
}

/**
 * Economia do lead no modal do anúncio: a MESMA conta da coluna do Manager
 * (`getRowLeadEconomics`), com o histograma e os trechos de vigência (D33) da MESMA
 * fonte — nunca o período de uma com os leads da outra.
 *
 * `source`: o detalhe do período do modal (agrupado, ou período trocado), quando há.
 * `detail`: o detalhe do anúncio pedido COM as datas das vigências, para a linha que veio
 * sem elas (o modal aberto pelos Boards, Insights ou Plano). Enquanto ele carrega, a
 * resposta é "carregando", não a falha.
 */
export function modalLeadEconomicsOutcome(params: {
  ad: unknown;
  source: unknown;
  detail: { data: unknown; loading: boolean } | null;
  spend: number | null;
  byPack: LeadEconomicsByPack;
}): RowLeadEconomicsOutcome {
  const { ad, source, detail, spend, byPack } = params;
  const fromSource = getLeadscoreRaw(source as any);
  let base = (fromSource != null ? source : ad) as Record<string, any> | null | undefined;
  if (fromSource == null && detail) {
    if (detail.data) base = detail.data as Record<string, any>;
    else if (detail.loading) return { unavailable: "period-split-stale" };
  }
  return getRowLeadEconomics(
    {
      pack_ids: (ad as Record<string, any> | null | undefined)?.pack_ids ?? null,
      spend,
      leadscore_histogram: getLeadscoreRaw(base as any) ?? getLeadscoreRaw(ad as any),
      leadscore_by_period: base?.leadscore_by_period ?? null,
    },
    byPack,
  );
}

export function buildSharedAdDetailModel({
  baseAd,
  detailAd,
  retentionFallback,
  creativeData,
  videoData,
  actionType,
  mqlLeadscoreMin = null,
}: BuildSharedAdDetailModelParams): SharedAdDetailModel {
  const source = {
    ...baseAd,
    ...(detailAd || {}),
  } as SharedMetricSource;
  // O detalhe traz o leadscore do PERÍODO DELE em `leadscore_values`; a linha do Manager
  // traz o do período do Manager em `leadscore_histogram`, que `getLeadscoreRaw` lê
  // primeiro. Com o período trocado no modal, o gasto novo dividia os MQLs do período
  // antigo (CPMQL, e teto/margem da economia do lead). Com leadscore no detalhe, só ele vale.
  if (detailAd && detailAd.leadscore_values !== undefined && detailAd.leadscore_histogram === undefined) {
    delete source.leadscore_histogram;
    // Os trechos de vigência (D33) são do mesmo período: os do Manager não servem ao do modal.
    if (detailAd.leadscore_by_period === undefined) delete source.leadscore_by_period;
  }

  const retentionSeries =
    normalizeCurve(source.video_play_curve_actions) ||
    normalizeCurve(baseAd.video_play_curve_actions) ||
    normalizeCurve(retentionFallback?.video_play_curve_actions);
  const resolvedRetentionSeries =
    retentionSeries.length > 0
      ? retentionSeries
      : normalizeCurve(retentionFallback?.video_play_curve_actions);

  const seriesBase = (source.series ?? baseAd.series) as Record<string, any> | null | undefined;
  const series = seriesBase
    ? {
        ...seriesBase,
        cpc: buildMetricSeriesFromSourceSeries(seriesBase as any, "cpc"),
        cplc: buildMetricSeriesFromSourceSeries(seriesBase as any, "cplc"),
        results: buildMetricSeriesFromSourceSeries(seriesBase as any, "results", { actionType }),
        cpr: buildMetricSeriesFromSourceSeries(seriesBase as any, "cpr", { actionType }),
        page_conv: buildMetricSeriesFromSourceSeries(seriesBase as any, "page_conv", { actionType }),
        website_ctr: buildMetricSeriesFromSourceSeries(seriesBase as any, "website_ctr"),
      }
    : null;

  const sourceForMedia = {
    ...source,
    adcreatives_videos_thumbs: source.adcreatives_videos_thumbs ?? baseAd.adcreatives_videos_thumbs,
  };

  const mqlMetrics = computeMqlMetricsFromLeadscore({
    spend: Number(source.spend || 0),
    leadscoreRaw: getLeadscoreRaw(source),
    mqlLeadscoreMin,
  });

  const creative = creativeData?.creative || {};
  const resolvedVideoId = resolvePrimaryVideoId(creativeData as any, creative, creativeData?.adcreatives_videos_ids);
  const resolvedIgMediaId = extractInstagramMediaId(creative);
  const resolvedMediaType = normalizeMediaType((creativeData as any)?.media_type);
  const resolvedActorId = extractActorIdFromCreative(creative);
  const resolvedVideoOwnerPageId = String((creativeData as any)?.video_owner_page_id || "");
  const videoWatchedP50Raw =
    source.video_watched_p50 ??
    baseAd.video_watched_p50 ??
    detailAd?.video_watched_p50;

  const cpc = getMetricNumericValueOrNull(source, "cpc");
  const cpr = actionType ? getMetricNumericValueOrNull(source, "cpr", { actionType }) : null;
  const pageConv = actionType ? getMetricNumericValueOrNull(source, "page_conv", { actionType }) : null;

  return {
    source,
    thumbnailUrl: getAdThumbnail(sourceForMedia),
    videoSourceUrl: videoData?.source_url || null,
    videoId: resolvedVideoId || null,
    igMediaId: resolvedIgMediaId || null,
    mediaType: resolvedMediaType,
    actorId: resolvedActorId || null,
    videoOwnerPageId: resolvedVideoOwnerPageId || null,
    retentionSeries: resolvedRetentionSeries,
    scrollStop: resolvedRetentionSeries.length > 1 ? resolvedRetentionSeries[1] / 100 : 0,
    videoWatchedP50: videoWatchedP50Raw != null ? Number(videoWatchedP50Raw) : undefined,
    results: actionType ? getMetricNumericValueOrNull(source, "results", { actionType }) : null,
    cpr,
    cpc,
    cpm: getMetricNumericValueOrNull(source, "cpm"),
    ctr: getMetricNumericValueOrNull(source, "ctr"),
    websiteCtr: getMetricNumericValueOrNull(source, "website_ctr"),
    connectRate: getMetricNumericValueOrNull(source, "connect_rate"),
    hook: getMetricNumericValueOrNull(source, "hook"),
    holdRate: getMetricNumericValueOrNull(source, "hold_rate"),
    pageConv,
    mqlCount: mqlMetrics.mqlCount ?? null,
    cpmql: toNumberOrNull(mqlMetrics.cpmql),
    hasCpr: cpr != null,
    hasCpc: cpc != null,
    hasSheetIntegration: hasLeadscoreData(source) || (mqlMetrics.cpmql ?? 0) > 0,
    series,
  };
}

interface UseSharedAdNameDetailOptions {
  ad: RankingsItem | null;
  dateStart?: string;
  dateStop?: string;
  actionType?: string;
  enabled?: boolean;
  /** Packs do contexto (ex.: os da conversa do chat). Vazio ou ausente: os do filtro global. */
  packIds?: string[];
}

export function useSharedAdNameDetail({
  ad,
  dateStart,
  dateStop,
  actionType,
  enabled = true,
  packIds: contextPackIds,
}: UseSharedAdNameDetailOptions) {
  const { selectedPackIds } = useFilters();
  const { mqlLeadscoreMin } = useMqlLeadscore();

  const adName = String(ad?.ad_name || "");
  const adId = String(ad?.ad_id || "");
  const groupKey = String(ad?.group_key || ad?.ad_name || "");
  const packIds = useMemo(() => (contextPackIds?.length ? contextPackIds : Array.from(selectedPackIds)), [contextPackIds, selectedPackIds]);

  const detailsEnabled = enabled && !!ad && !!adName && !!dateStart && !!dateStop;
  const detailQuery = useAdNameDetails(adName, dateStart || "", dateStop || "", packIds, detailsEnabled);
  // packIds tambem aqui: sem o contexto, criativo e video caem no silo do ATOR —
  // num pack compartilhado o anuncio pode nao existir la e o player fica sem fonte.
  const creativeQuery = useAdCreative(adId, enabled && !!ad && !!adId, packIds);

  const creative = creativeQuery.data?.creative || {};
  const videoId = resolvePrimaryVideoId(creativeQuery.data as any, creative, creativeQuery.data?.adcreatives_videos_ids);
  const igMediaId = extractInstagramMediaId(creative);
  const mediaType = normalizeMediaType((creativeQuery.data as any)?.media_type);
  const actorId = extractActorIdFromCreative(creative);
  const videoOwnerPageId = String((creativeQuery.data as any)?.video_owner_page_id || "");

  const hasCurveFromPrimarySource = useMemo(() => {
    return (
      normalizeCurve(ad?.video_play_curve_actions).length > 0 ||
      normalizeCurve((detailQuery.data as any)?.video_play_curve_actions).length > 0
    );
  }, [ad, detailQuery.data]);

  const retentionQuery = useAdPerformanceRetention(
    {
      date_start: dateStart || "",
      date_stop: dateStop || "",
      group_by: "ad_name",
      group_key: groupKey,
      pack_ids: packIds.length > 0 ? packIds : undefined,
    },
    // Anúncio de imagem não tem curva: não vale pedir (a função do servidor já devolve
    // vazio desde a 172, mas a consulta é cara — varre `ad_metrics`).
    enabled && !!ad && !!groupKey && !!dateStart && !!dateStop && !hasCurveFromPrimarySource &&
      normalizeMediaType((ad as any)?.media_type) !== "image",
  );

  const videoQuery = useVideoSource(
    {
      video_id: videoId,
      ig_media_id: igMediaId || undefined,
      actor_id: actorId || undefined,
      ad_id: adId || undefined,
      video_owner_page_id: videoOwnerPageId || undefined,
      pack_ids: packIds.length > 0 ? packIds.join(",") : undefined,
    },
    enabled && !!ad && mediaType !== "image" && (!!videoId || !!igMediaId),
  );

  const model = useMemo(() => {
    if (!ad) {
      return null;
    }

    return buildSharedAdDetailModel({
      baseAd: ad,
      detailAd: (detailQuery.data as any) || null,
      retentionFallback: retentionQuery.data || null,
      creativeData: creativeQuery.data || null,
      videoData: videoQuery.data || null,
      actionType,
      // O corte da linha que abriu o modal (o Manager carimba o dos packs dela), senão o da tela.
      mqlLeadscoreMin: rowMqlCut(ad, mqlLeadscoreMin),
    });
  }, [ad, actionType, creativeQuery.data, detailQuery.data, mqlLeadscoreMin, retentionQuery.data, videoQuery.data]);

  return {
    model,
    detailData: detailQuery.data,
    creativeData: creativeQuery.data,
    videoData: videoQuery.data,
    retentionData: retentionQuery.data,
    isLoadingDetail: detailQuery.isLoading,
    isLoadingMedia: creativeQuery.isLoading || videoQuery.isLoading,
    error: detailQuery.error || retentionQuery.error || creativeQuery.error || videoQuery.error || null,
  };
}
