import { apiClient } from './client'
import type { DirectShareEntry, FolderAccessChanges, FolderShareDetail, FolderShareEntry, FolderShareScope, PackFolder, PackFolderMembers } from '@/lib/types'
import { getActiveCustomColumns } from '@/lib/metrics/customColumnsRegistry'
import { attachLeadPeriodCuts } from '@/lib/utils/leadEconomics'
import { asRowPayload, type ColumnarPayload } from './managerColumns'
import type { DriveFile, LaunchProgress, LaunchRequest, LaunchTemplate, LibraryMedia } from '@/lib/campaignLaunch/types'
import { ANALYTICS_REQUEST_TIMEOUT_MS } from './limits'
import {
  GetMeResponse,
  GetAdsRequest,
  GetAdsResponse,
  GetVideoSourceRequest,
  GetVideoSourceResponse,
  MediaSourceUrlsBatchResponse,
  GetImageSourceRequest,
  GetImageSourceResponse,
  AuthTokenRequest,
  AuthTokenResponse,
  AuthUrlResponse,
  FacebookAdAccount,
  RankingsRequest,
  RankingsResponse,
  RankingsSeriesRequest,
  RankingsSeriesResponse,
  RankingsRetentionRequest,
  RankingsRetentionResponse,
  RankingsChildrenItem,
  AdCreativeResponse,
  ListSpreadsheetsResponse,
  ListWorksheetsResponse,
  ListGoogleConnectionsResponse,
  SheetColumnsResponse,
  DateColumnProbe,
  ClearEnrichmentResult,
  SheetIntegrationRequest,
  SaveSheetIntegrationResponse,
  SheetSyncJobProgress,
  SheetColumnMapping,
  UpdateEntityStatusResponse,
  UpdateEntityBudgetResponse,
  BatchBudgetResponse,
  BatchStatusResponse,
  StatusSyncResponse,
  AdsSearchResponse,
  AdTranscriptionResponse,
  PackTranscriptionStatus,
  MetaUsageSummaryResponse,
  MetaUsageCallsParams,
  MetaUsageCallsResponse,
  MetaUsageDistinctResponse,
  PackActivityResponse,
  TagItem,
  TagAssignResult,
  BoardItem,
  BoardGroupItem,
  ChatStatusResponse,
  ChatConversation,
  ChatMessage,
  ChatCreateConversationResponse,
  ChatMessagesResponse,
  ChatSendMessageResponse,
} from './schemas'
import type { BulkSheetIntegrationResponse, BulkSheetSyncProgress, RevalidatedSheetName } from './schemas'
import { env } from '@/lib/config/env'
import type { CreateSharePayload, CreateShareResponse, ShareSummary } from '@/lib/share/types'
import type { LeadEconomics } from '@/lib/utils/leadEconomics'
import type { BulkPackJudgmentPayload, BulkPackJudgmentResponse, BulkPackJudgmentResult } from '@/lib/utils/packJudgmentBulk'
import type { JudgmentGovernor, JudgmentPreset } from '@/lib/utils/folderJudgment'
import type { PresetBody } from '@/lib/utils/judgmentPresets'

// Tipos simples para o fluxo de onboarding inicial
export interface OnboardingStatusResponse {
  has_completed_onboarding: boolean
  initial_settings_configured: boolean
  facebook_connected: boolean
  validation_criteria_configured: boolean
}

export interface InitialSettingsRequest {
  language: string
  currency: string
  niche?: string
}

export interface McpToken {
  id: string
  name: string
  prefix: string
  created_at: string
  last_used_at: string | null
}

export interface SuccessResponse {
  success: boolean
}

/**
 * 140: `include_custom=true` nas rotas de detalhe/filhos quando algum pack selecionado
 * tem coluna vinculada (registro ativo publicado pela página). Sem vínculo, nada é
 * pedido e a RPC não agrega histograma nenhum.
 */
function appendIncludeCustom(qs: URLSearchParams): void {
  if (getActiveCustomColumns().length > 0) qs.append('include_custom', 'true')
}

/** 184 (D33): cortes de vigência da economia do lead — só quando algum pack tem vigências. */
function appendLeadPeriodStarts(qs: URLSearchParams, starts: readonly string[] | undefined): void {
  starts?.forEach((start) => qs.append('lead_period_starts', start))
}

function withRowLeadPeriodCuts(response: RankingsResponse, starts: readonly string[] | undefined): RankingsResponse {
  withLeadPeriodCuts(response.data, starts)
  return response
}

/** Linhas da resposta com os trechos de vigência ligados aos cortes que a consulta mandou. */
function withLeadPeriodCuts<T>(rows: T, starts: readonly string[] | undefined): T {
  attachLeadPeriodCuts(Array.isArray(rows) ? rows : [rows], starts)
  return rows
}

export const api = {
  // Health check
  health: {
    check: (): Promise<{ status: string; service: string; version: string }> =>
      apiClient.get('/health'),
  },

  // Onboarding inicial
  onboarding: {
    getStatus: (): Promise<OnboardingStatusResponse> =>
      apiClient.get('/onboarding/status'),
    saveInitialSettings: (data: InitialSettingsRequest): Promise<SuccessResponse> =>
      apiClient.post('/onboarding/initial-settings', data),
    complete: (): Promise<SuccessResponse> =>
      apiClient.post('/onboarding/complete'),
    reset: (): Promise<SuccessResponse> =>
      apiClient.post('/onboarding/reset'),
  },

  // Facebook OAuth
  auth: {
    getUrl: (): Promise<AuthUrlResponse> => 
      apiClient.get('/facebook/auth/url', { params: { redirect_uri: env.FB_REDIRECT_URI } }),
    
    exchangeToken: (data: AuthTokenRequest): Promise<AuthTokenResponse> =>
      apiClient.post('/facebook/auth/token', { ...data, redirect_uri: env.FB_REDIRECT_URI }),
  },

  // Facebook API
  facebook: {
    getMe: (): Promise<GetMeResponse> =>
      apiClient.get('/facebook/me'),
    
    getAdAccounts: (): Promise<FacebookAdAccount[]> =>
      apiClient.get('/facebook/adaccounts'),
    
    syncAdAccounts: (): Promise<{ ok: boolean; count: number }> =>
      apiClient.post('/facebook/adaccounts/sync'),
    
    getAds: (params: GetAdsRequest): Promise<GetAdsResponse> =>
      apiClient.postAds('/facebook/ads', params),
    
    startAdsJob: (params: GetAdsRequest): Promise<{ job_id: string; status: string; message: string }> =>
      apiClient.post('/facebook/ads-progress', params),
    
    getJobProgress: (jobId: string): Promise<{ status: string; progress: number; message: string; data?: any; pack_id?: string; result_count?: number; details?: any }> =>
      apiClient.getWithTimeout(`/facebook/ads-progress/${jobId}`, 60000), // 60 segundos (requests agora são rápidos com arquitetura "2 fases")

    getTranscriptionProgress: (jobId: string): Promise<{ status: string; progress: number; message: string; details?: any }> =>
      apiClient.getWithTimeout(`/facebook/transcription-progress/${jobId}`, 60000),
    
    getVideoSource: (params: GetVideoSourceRequest): Promise<GetVideoSourceResponse> =>
      apiClient.get('/facebook/video-source', { params }),

    /** URLs de mídia (vídeo + imagem em alta) por ad_name — export CSV.
     * Timeout de 5min: uma rodada FRIA (centenas de mídias sem cache, vídeos a 4 por vez)
     * passa de 2min com folga; o backend cacheia conforme resolve, então retentar após
     * timeout é barato. Rodadas seguintes são majoritariamente cache. */
    getMediaSourceUrlsBatch: (adNames: string[], packIds?: string[]): Promise<MediaSourceUrlsBatchResponse> =>
      // `pack_ids` NAO e opcional na pratica para pack compartilhado: sem ele o backend
      // procura os anuncios no silo de quem pediu, e o convidado recebe "sem midia".
      apiClient.post('/facebook/media-source-urls/batch', { ad_names: adNames, pack_ids: packIds }, { timeout: 300000 }),

    getImageSource: (params: GetImageSourceRequest): Promise<GetImageSourceResponse> =>
      apiClient.get('/facebook/image-source', { params }),
    
    /**
     * Inicia refresh do pack. `chainSheetsAfterMeta` pede ao BACKEND para
     * encadear o sync do Leadscore após o Meta; a response diz `server_chain`
     * (true ⇒ o frontend NÃO deve disparar sheets — orquestrador único; ausente
     * = backend antigo/flag off ⇒ fluxo client-side atual).
     */
    // refresh_type "window_edit" = edição do período do pack: `windowEdit` leva o
    // período novo; o backend busca a fatia que ele pede e, no fim, troca as datas.
    refreshPack: (packId: string, untilDate: string, refreshType: "since_last_refresh" | "full_period" | "window_edit" = "since_last_refresh", skipSheetsSync: boolean = false, chainSheetsAfterMeta: boolean = false, sheetIntegrationId?: string, windowEdit?: { date_start: string; date_stop: string }): Promise<{ job_id?: string; status: string; message: string; pack_id: string; date_range: { since: string; until: string }; sync_job_id?: string; server_chain?: boolean; removido?: { dias_apagados: number; cabeca_apagada: number; inventario_ajustado: number; inventario_removido: number; ads_removidos: number; thumbs_removidas: number } }> =>
      apiClient.post(`/facebook/refresh-pack/${packId}`, { until_date: untilDate, refresh_type: refreshType, skip_sheets_sync: skipSheetsSync, chain_sheets_after_meta: chainSheetsAfterMeta, sheet_integration_id: sheetIntegrationId, ...(windowEdit ? { date_start: windowEdit.date_start, date_stop: windowEdit.date_stop } : {}) }),

    /** Retorna contagens e listas de ads por categoria de transcrição para um pack. */
    getPackTranscriptionStatus: (packId: string): Promise<PackTranscriptionStatus> =>
      apiClient.get(`/facebook/packs/${packId}/transcription-status`),

    /** Inicia apenas a transcrição dos vídeos do pack (sem refresh). Retorna transcription_job_id para polling.
     * forceNoAudio retenta também os failed-sem-áudio (escape para falsos positivos).
     * already_running: já havia um job vivo deste pack — o id devolvido é o dele, nenhum job novo foi criado. */
    startPackTranscription: (packId: string, adNames?: string[], forceNoAudio?: boolean): Promise<{ message: string; pack_id: string; pack_name: string; transcription_job_id: string | null; already_running?: boolean }> =>
      apiClient.post(`/facebook/packs/${packId}/transcribe`, {
        ...(adNames ? { ad_names: adNames } : {}),
        ...(forceNoAudio ? { force_no_audio: true } : {}),
      }),

    /** Inicia ou reinicia a transcrição de um anúncio por ad_name. */
    transcribeAd: (adName: string, packIds?: string[]): Promise<{ message: string; ad_name: string }> =>
      apiClient.post('/facebook/transcription/start', { ad_name: adName, pack_ids: packIds }),
    
    /** Jobs ativos (heartbeat recente) do usuário — usado para re-attach de progresso após reload/login. */
    getActiveJobs: (): Promise<{ jobs: Array<{ job_id: string; status: string; progress: number; message: string | null; type: string | null; pack_id: string | null; pack_name: string | null; integration_id: string | null; updated_at: string }> }> =>
      apiClient.get('/facebook/jobs/active'),

    /**
     * `skipRefresh`: preserva o refresh de pack (e o sync de planilha encadeado nele).
     * O logout manda true — atualização de pack é trabalho que o usuário PEDIU e que
     * grava dado; matá-la no logout era incoerente com fechar a aba, que deixa
     * terminar. O botão de cancelar explícito não manda, porque ali o usuário está
     * dizendo exatamente "pare isso".
     */
    cancelJobsBatch: (jobIds: string[], reason?: string, skipRefresh?: boolean): Promise<{ cancelled_count: number; total_requested: number; preserved_count?: number; message: string }> =>
      apiClient.post('/facebook/jobs/cancel-batch', { job_ids: jobIds, reason: reason || 'Cancelado durante logout', skip_refresh: !!skipRefresh }),

    updateAdStatus: (adId: string, status: "PAUSED" | "ACTIVE", packIds?: string[]): Promise<UpdateEntityStatusResponse> =>
      // Contexto de pack: o backend so o usa p/ PROPOR silo (exige papel + entidade no pack).
      apiClient.post(`/facebook/ads/${encodeURIComponent(adId)}/status`, { status, pack_ids: packIds }),

    updateAdsetStatus: (adsetId: string, status: "PAUSED" | "ACTIVE", packIds?: string[]): Promise<UpdateEntityStatusResponse> =>
      apiClient.post(`/facebook/adsets/${encodeURIComponent(adsetId)}/status`, { status, pack_ids: packIds }),

    updateCampaignStatus: (campaignId: string, status: "PAUSED" | "ACTIVE", packIds?: string[]): Promise<UpdateEntityStatusResponse> =>
      apiClient.post(`/facebook/campaigns/${encodeURIComponent(campaignId)}/status`, { status, pack_ids: packIds }),

    /** Edita o orçamento de um conjunto (ABO). Valores em SUBUNIDADE da moeda da conta; exatamente um dos campos. */
    updateAdsetBudget: (adsetId: string, budget: { daily_budget?: number; lifetime_budget?: number }, packIds?: string[]): Promise<UpdateEntityBudgetResponse> =>
      apiClient.post(`/facebook/adsets/${encodeURIComponent(adsetId)}/budget`, { ...budget, pack_ids: packIds }),

    /** Edita o orçamento de uma campanha (CBO). Valores em SUBUNIDADE da moeda da conta; exatamente um dos campos. */
    updateCampaignBudget: (campaignId: string, budget: { daily_budget?: number; lifetime_budget?: number }, packIds?: string[]): Promise<UpdateEntityBudgetResponse> =>
      apiClient.post(`/facebook/campaigns/${encodeURIComponent(campaignId)}/budget`, { ...budget, pack_ids: packIds }),

    /**
     * Ajuste de orçamento em lote. percent sobre o valor vigente de cada um; delta/fixed em
     * SUBUNIDADE e com budget_type (quem tiver o outro tipo é pulado).
     */
    batchUpdateBudget: (
      entityType: "adset" | "campaign",
      body: { ids: string[]; mode: "percent" | "delta" | "fixed"; percent?: number; amount?: number; budget_type?: "daily" | "lifetime" },
      packIds?: string[],
    ): Promise<BatchBudgetResponse> =>
      apiClient.post(`/facebook/${entityType === "adset" ? "adsets" : "campaigns"}/batch-budget`, { ...body, pack_ids: packIds }),

    batchUpdateAdStatus: (adIds: string[], status: "PAUSED" | "ACTIVE", packIds?: string[]): Promise<BatchStatusResponse> =>
      apiClient.post("/facebook/ads/batch-status", { ad_ids: adIds, status, pack_ids: packIds }),

    batchUpdateAdsetStatus: (ids: string[], status: "PAUSED" | "ACTIVE", packIds?: string[]): Promise<BatchStatusResponse> =>
      apiClient.post("/facebook/adsets/batch-status", { ids, status, pack_ids: packIds }),

    batchUpdateCampaignStatus: (ids: string[], status: "PAUSED" | "ACTIVE", packIds?: string[]): Promise<BatchStatusResponse> =>
      apiClient.post("/facebook/campaigns/batch-status", { ids, status, pack_ids: packIds }),

    /** Sync leve on-focus: relê do Meta o effective_status dos ads e pais dos packs (TTL 5 min server-side). */
    syncPacksStatus: (packIds: string[]): Promise<StatusSyncResponse> =>
      apiClient.post("/facebook/packs/status-sync", { pack_ids: packIds }),
  },

  bulkAds: {
    searchAds: (params: {
      q?: string
      q_adset?: string
      q_campaign?: string
      pack_id?: string
      limit?: number
      offset?: number
    }): Promise<AdsSearchResponse> => {
      const qs = new URLSearchParams()
      if (params.q) qs.set('q', params.q)
      if (params.q_adset) qs.set('q_adset', params.q_adset)
      if (params.q_campaign) qs.set('q_campaign', params.q_campaign)
      if (params.pack_id) qs.set('pack_id', params.pack_id)
      if (params.limit !== undefined) qs.set('limit', String(params.limit))
      if (params.offset !== undefined) qs.set('offset', String(params.offset))
      const query = qs.toString()
      return apiClient.get(`/facebook/ads/search${query ? `?${query}` : ''}`)
    },
  },

  // Duplicação de campanha com criativos novos (backend/app/routes/campaign_launch.py)
  campaignLaunch: {
    getTemplate: (adId: string): Promise<LaunchTemplate> =>
      apiClient.getWithTimeout(`/campaign-launch/template/${encodeURIComponent(adId)}`, 60000),

    launch: (request: LaunchRequest): Promise<{ job_id: string; total_items: number }> =>
      apiClient.post('/campaign-launch', request, { timeout: 120000 }),

    getLatest: (): Promise<{ launch: LaunchProgress | null }> => apiClient.get('/campaign-launch/latest'),

    getProgress: (jobId: string): Promise<LaunchProgress> =>
      apiClient.getWithTimeout(`/campaign-launch/${encodeURIComponent(jobId)}`, 60000),

    retry: (jobId: string, itemIds?: string[]): Promise<{ job_id: string; retried: number }> =>
      apiClient.post(`/campaign-launch/${encodeURIComponent(jobId)}/retry`, { item_ids: itemIds ?? null }),

    uploadImage: (
      file: File,
      fields: { account_id: string; fingerprint: string; width?: number | null; height?: number | null },
      signal?: AbortSignal,
    ): Promise<LibraryMedia> => {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('account_id', fields.account_id)
      formData.append('fingerprint', fields.fingerprint)
      if (fields.width) formData.append('width', String(fields.width))
      if (fields.height) formData.append('height', String(fields.height))
      return apiClient.postMultipart('/campaign-launch/media/image', formData, { signal })
    },

    startVideo: (body: {
      account_id: string
      fingerprint: string
      file_name: string
      content_type: string
      size_bytes: number
      width?: number | null
      height?: number | null
      duration_ms?: number | null
    }): Promise<LibraryMedia> => apiClient.post('/campaign-launch/media/video/start', body, { timeout: 60000 }),

    sendVideoChunk: (mediaId: string, startOffset: number, chunk: Blob, signal?: AbortSignal): Promise<LibraryMedia> => {
      const formData = new FormData()
      formData.append('start_offset', String(startOffset))
      formData.append('chunk', chunk, 'chunk')
      return apiClient.postMultipart(`/campaign-launch/media/video/${encodeURIComponent(mediaId)}/chunk`, formData, { signal })
    },

    getMedia: (ids: string[]): Promise<{ media: LibraryMedia[] }> =>
      apiClient.get(`/campaign-launch/media?ids=${encodeURIComponent(ids.join(','))}`),

    listDriveFolder: (url: string): Promise<{ folder: { id: string; name: string }; files: DriveFile[] }> =>
      apiClient.getWithTimeout(`/campaign-launch/drive/folder?url=${encodeURIComponent(url)}`, 60000),

    importFromDrive: (accountId: string, files: DriveFile[]): Promise<{ media: LibraryMedia[] }> =>
      apiClient.post('/campaign-launch/drive/import', {
        account_id: accountId,
        files: files.map((f) => ({
          id: f.id,
          name: f.name,
          mime_type: f.mime_type,
          size_bytes: f.size_bytes,
          md5: f.md5,
          width: f.width,
          height: f.height,
          duration_ms: f.duration_ms,
        })),
      }),
  },

  // Analytics (Supabase)
  analytics: {
    // Endpoint histórico, mantido por compatibilidade.
    // `options.signal` permite que o TanStack Query aborte o HTTP em-voo
    // (ex.: queryClient.cancelQueries() no logout) — sem ele a query pesada
    // continua rodando no backend até estourar o statement_timeout (57014).
    //
    // 161: pedimos a resposta em COLUNAS (`format: 'columns'`) e a convertemos em
    // linhas aqui, num ponto só — Manager, Boards, Explorer e Insights recebem o
    // formato de sempre. Colunas trafegam ~45% menores; o navegador usa linhas.
    // Ver lib/api/managerColumns.ts.
    getRankings: async (params: RankingsRequest, options?: { signal?: AbortSignal }): Promise<RankingsResponse> =>
      withRowLeadPeriodCuts(asRowPayload(
        await apiClient.post<RankingsResponse | ColumnarPayload | unknown[]>('/analytics/rankings', { ...params, format: 'columns' }, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS }),
      ) as RankingsResponse, params.lead_period_starts),
    // Alias semântico para evolução futura: mesma payload, rota nova
    getAdPerformance: async (params: RankingsRequest, options?: { signal?: AbortSignal }): Promise<RankingsResponse> =>
      withRowLeadPeriodCuts(asRowPayload(
        await apiClient.post<RankingsResponse | ColumnarPayload | unknown[]>('/analytics/ad-performance', { ...params, format: 'columns' }, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS }),
      ) as RankingsResponse, params.lead_period_starts),
    getRankingsSeries: (params: RankingsSeriesRequest, options?: { signal?: AbortSignal }): Promise<RankingsSeriesResponse> =>
      apiClient.post('/analytics/rankings/series', params, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS }),
    getRankingsRetention: (params: RankingsRetentionRequest, options?: { signal?: AbortSignal }): Promise<RankingsRetentionResponse> =>
      apiClient.post('/analytics/rankings/retention', params, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS }),
    // 140: rotas de detalhe/filhos só agregam os histogramas das colunas vinculadas
    // quando pedido — e só há o que pedir quando algum pack selecionado tem vínculo
    // (o registro ativo é publicado pela página que conhece os packs).
    getRankingsChildren: (
      adName: string,
      params: { date_start: string; date_stop: string; lead_period_starts?: string[]; order_by?: string; pack_ids?: string[] },
      options?: { signal?: AbortSignal }
    ): Promise<{ data: any[] }> => {
      const qs = new URLSearchParams()
      qs.append('date_start', params.date_start)
      qs.append('date_stop', params.date_stop)
      if (params.order_by) qs.append('order_by', params.order_by)
      params.pack_ids?.forEach((packId) => {
        if (packId) qs.append('pack_ids', packId)
      })
      appendIncludeCustom(qs)
      appendLeadPeriodStarts(qs, params.lead_period_starts)
      return (apiClient.get(`/analytics/rankings/ad-name/${encodeURIComponent(adName)}/children?${qs.toString()}`, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS }) as Promise<{ data: any[] }>).then((response) => {
        withLeadPeriodCuts(response?.data, params.lead_period_starts)
        return response
      })
    },
    getAdDetails: (
      adId: string,
      params: { date_start: string; date_stop: string; lead_period_starts?: string[]; pack_ids?: string[] },
      options?: { signal?: AbortSignal }
    ): Promise<RankingsChildrenItem> => {
      const qs = new URLSearchParams()
      qs.append('date_start', params.date_start)
      qs.append('date_stop', params.date_stop)
      params.pack_ids?.forEach((packId) => {
        if (packId) qs.append('pack_ids', packId)
      })
      appendIncludeCustom(qs)
      appendLeadPeriodStarts(qs, params.lead_period_starts)
      return (apiClient.get(`/analytics/rankings/ad-id/${encodeURIComponent(adId)}?${qs.toString()}`, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS }) as Promise<RankingsChildrenItem>).then((item) => withLeadPeriodCuts(item, params.lead_period_starts))
    },
    getAdCreative: (adId: string, options?: { signal?: AbortSignal; packIds?: string[] }): Promise<AdCreativeResponse> =>
      apiClient.get(`/analytics/rankings/ad-id/${encodeURIComponent(adId)}/creative`, {
        signal: options?.signal,
        // Pack compartilhado: o criativo vive no silo do dono.
        params: options?.packIds?.length ? { pack_ids: options.packIds.join(",") } : undefined,
      }),
    getAdHistory: (
      adId: string,
      params: { date_start: string; date_stop: string; pack_ids?: string[] },
      options?: { signal?: AbortSignal }
    ): Promise<{ data: any[] }> => {
      const qs = new URLSearchParams()
      qs.append('date_start', params.date_start)
      qs.append('date_stop', params.date_stop)
      params.pack_ids?.forEach((packId) => {
        if (packId) qs.append('pack_ids', packId)
      })
      return apiClient.get(`/analytics/rankings/ad-id/${encodeURIComponent(adId)}/history?${qs.toString()}`, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS })
    },
    getAdNameDetails: (
      adName: string,
      params: { date_start: string; date_stop: string; lead_period_starts?: string[]; pack_ids?: string[] },
      options?: { signal?: AbortSignal }
    ): Promise<RankingsChildrenItem> => {
      const qs = new URLSearchParams()
      qs.append('date_start', params.date_start)
      qs.append('date_stop', params.date_stop)
      params.pack_ids?.forEach((packId) => {
        if (packId) qs.append('pack_ids', packId)
      })
      appendIncludeCustom(qs)
      appendLeadPeriodStarts(qs, params.lead_period_starts)
      return (apiClient.get(`/analytics/rankings/ad-name/${encodeURIComponent(adName)}/details?${qs.toString()}`, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS }) as Promise<RankingsChildrenItem>).then((item) => withLeadPeriodCuts(item, params.lead_period_starts))
    },
    getAdNameHistory: (
      adName: string,
      params: { date_start: string; date_stop: string; pack_ids?: string[] },
      options?: { signal?: AbortSignal }
    ): Promise<{ data: any[] }> => {
      const qs = new URLSearchParams()
      qs.append('date_start', params.date_start)
      qs.append('date_stop', params.date_stop)
      params.pack_ids?.forEach((packId) => {
        if (packId) qs.append('pack_ids', packId)
      })
      return apiClient.get(`/analytics/rankings/ad-name/${encodeURIComponent(adName)}/history?${qs.toString()}`, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS })
    },
    getTranscription: async (adName: string): Promise<AdTranscriptionResponse | null> => {
      try {
        return await (apiClient.get('/analytics/transcription', { params: { ad_name: adName } }) as Promise<AdTranscriptionResponse>);
      } catch (err: any) {
        if (err?.status === 404) return null;
        throw err;
      }
    },
    getTranscriptionsBatch: async (adNames: string[], packIds?: string[]): Promise<Record<string, string>> => {
      if (!adNames.length) return {};
      // Pack compartilhado: a transcricao vive no silo do dono.
      return apiClient.post('/analytics/transcriptions/batch', { ad_names: adNames, pack_ids: packIds }) as Promise<Record<string, string>>;
    },
    getAdsetDetails: (
      adsetId: string,
      params: { date_start: string; date_stop: string; pack_ids?: string[] },
      options?: { signal?: AbortSignal }
    ): Promise<any> => {
      const qs = new URLSearchParams()
      qs.append('date_start', params.date_start)
      qs.append('date_stop', params.date_stop)
      params.pack_ids?.forEach((packId) => {
        if (packId) qs.append('pack_ids', packId)
      })
      appendIncludeCustom(qs)
      return apiClient.get(`/analytics/rankings/adset-id/${encodeURIComponent(adsetId)}?${qs.toString()}`, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS })
    },
    getAdsetChildren: (
      adsetId: string,
      params: { date_start: string; date_stop: string; lead_period_starts?: string[]; order_by?: string; pack_ids?: string[] },
      options?: { signal?: AbortSignal }
    ): Promise<{ data: any[] }> => {
      const qs = new URLSearchParams()
      qs.append('date_start', params.date_start)
      qs.append('date_stop', params.date_stop)
      if (params.order_by) qs.append('order_by', params.order_by)
      params.pack_ids?.forEach((packId) => {
        if (packId) qs.append('pack_ids', packId)
      })
      appendIncludeCustom(qs)
      appendLeadPeriodStarts(qs, params.lead_period_starts)
      return (apiClient.get(`/analytics/rankings/adset-id/${encodeURIComponent(adsetId)}/children?${qs.toString()}`, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS }) as Promise<{ data: any[] }>).then((response) => {
        withLeadPeriodCuts(response?.data, params.lead_period_starts)
        return response
      })
    },
    getCampaignChildren: (
      campaignId: string,
      params: { date_start: string; date_stop: string; lead_period_starts?: string[]; order_by?: string; action_type?: string; pack_ids?: string[] },
      options?: { signal?: AbortSignal }
    ): Promise<{ data: any[] }> => {
      const qs = new URLSearchParams()
      qs.set('date_start', params.date_start)
      qs.set('date_stop', params.date_stop)
      if (params.order_by) qs.set('order_by', params.order_by)
      if (params.action_type) qs.set('action_type', params.action_type)
      params.pack_ids?.forEach((packId) => {
        if (packId) qs.append('pack_ids', packId)
      })
      appendIncludeCustom(qs)
      appendLeadPeriodStarts(qs, params.lead_period_starts)
      const query = qs.toString()
      return (apiClient.get(`/analytics/rankings/campaign-id/${encodeURIComponent(campaignId)}/children${query ? `?${query}` : ''}`, { signal: options?.signal, timeout: ANALYTICS_REQUEST_TIMEOUT_MS }) as Promise<{ data: any[] }>).then((response) => {
        withLeadPeriodCuts(response?.data, params.lead_period_starts)
        return response
      })
    },
    listPacks: (includeAds?: boolean): Promise<{ success: boolean; packs: any[] }> =>
      apiClient.get('/analytics/packs', { params: { include_ads: includeAds || false } }),
    getPack: (packId: string, includeAds: boolean = true): Promise<{ success: boolean; pack: any }> =>
      apiClient.get(`/analytics/packs/${packId}`, { params: { include_ads: includeAds } }),
    getPackThumbnailCache: (packId: string): Promise<{ success: boolean; pack_id: string; thumbnails: any[]; ready?: boolean; ready_count?: number; total?: number }> =>
      apiClient.get(`/analytics/packs/${packId}/thumbnail-cache`),
    deletePack: (packId: string, adIds: string[] = []): Promise<{ success: boolean; pack_id: string; stats: { pack_deleted: boolean; ads_deleted: number; metrics_deleted: number; storage_thumbs_candidates: number; storage_thumbs_deleted: number; storage_thumbs_kept: number } }> =>
      apiClient.deleteWithBody(`/analytics/packs/${packId}`, { ad_ids: adIds }),
    updatePackAutoRefresh: (packId: string, autoRefresh: boolean): Promise<{ success: boolean; pack_id: string; auto_refresh: boolean }> =>
      apiClient.patch(`/analytics/packs/${packId}/auto-refresh`, { auto_refresh: autoRefresh }),
    // Prévia do recorte: o que sai do pack se o período virar este. Só leitura.
    previewPackDateRange: (packId: string, dateStart: string, dateStop: string): Promise<{ success: boolean; pack_id: string; dias: number; investimento: number; linhas: number; anuncios: number }> =>
      apiClient.get(`/analytics/packs/${packId}/date-range/preview`, { params: { date_start: dateStart, date_stop: dateStop } }),

    updatePackName: (packId: string, name: string): Promise<{ success: boolean; pack_id: string; name: string }> =>
      apiClient.patch(`/analytics/packs/${packId}/name`, { name }),
    /**
     * Overrides de julgamento do pack. Chave ausente = não mexe; chave com `null`
     * = limpa o override e volta a herdar de user_preferences. Por isso o payload
     * é montado pelo chamador, não normalizado aqui.
     */
    updatePackJudgment: (
      packId: string,
      // So os campos inerentes ao pack. diagnostic_cost_metric e controle de
      // visualizacao e vive em user_preferences — o backend recusa a chave.
      judgment: {
        mql_leadscore_min?: number | null
        target_cpr?: Record<string, number> | null
        // Documento inteiro (produtos + faixas); o backend valida com as mesmas
        // regras de `validateLeadEconomics`. `null` limpa o cadastro.
        lead_economics?: LeadEconomics | null
      }
    ): Promise<{ success: boolean; pack_id: string; judgment: Record<string, unknown> }> =>
      apiClient.patch(`/analytics/packs/${packId}/judgment`, judgment),
    /**
     * Os mesmos critérios para N packs (Biblioteca → Mais → Critérios de julgamento).
     * Chave ausente = não mexe em nenhum pack. `target_cpr` é PATCH por evento (valor
     * define, null remove; os outros eventos de cada pack ficam). Dono e editor
     * recebem; viewer e pack sem acesso voltam como `skipped`.
     */
    /** Packs com campos do critério definidos por uma pasta (dono único): {pack_id: pasta + o que ela define}. */
    getJudgmentGovernors: (packIds: string[]): Promise<{ governors: Record<string, JudgmentGovernor> }> =>
      apiClient.post('/analytics/packs/judgment-governors', { pack_ids: packIds }),
    updatePackJudgmentBulk: (payload: { pack_ids: string[]; folder_id?: string } & BulkPackJudgmentPayload): Promise<BulkPackJudgmentResponse> =>
      apiClient.post('/analytics/packs/bulk-judgment', payload),
    /**
     * Histórico de ações do pack (P3.5). Qualquer membro lê — todos já veem os
     * efeitos das ações; esconder o autor não protegeria nada.
     *
     * Paginação por cursor (`before`), não por offset: o feed cresce pelo topo e
     * um offset passaria a apontar para a linha errada assim que entrasse ação nova.
     */
    getPackActivity: (
      packId: string,
      params: { limit?: number; before?: string; actorId?: string; signal?: AbortSignal } = {}
    ): Promise<PackActivityResponse> => {
      const qs = new URLSearchParams()
      if (params.limit !== undefined) qs.set('limit', String(params.limit))
      if (params.before) qs.set('before', params.before)
      if (params.actorId) qs.set('actor_id', params.actorId)
      const query = qs.toString()
      // `signal` threadado até o Axios: sem ele, sair da tela (ou deslogar) deixa
      // a request viva e o cancelamento do TanStack não chega ao backend.
      return apiClient.get(`/analytics/packs/${packId}/activity${query ? `?${query}` : ''}`, {
        signal: params.signal,
      })
    },
  },

  // Meta API usage (quota monitoring)
  metaUsage: {
    getSummary: (): Promise<MetaUsageSummaryResponse> =>
      apiClient.get('/meta-usage/summary'),

    listCalls: (params: MetaUsageCallsParams = {}): Promise<MetaUsageCallsResponse> => {
      const qs = new URLSearchParams()
      if (params.route) qs.set('route', params.route)
      if (params.service_name) qs.set('service_name', params.service_name)
      if (params.ad_account_id) qs.set('ad_account_id', params.ad_account_id)
      if (params.from) qs.set('from', params.from)
      if (params.to) qs.set('to', params.to)
      if (params.min_cputime !== undefined) qs.set('min_cputime', String(params.min_cputime))
      if (params.page !== undefined) qs.set('page', String(params.page))
      if (params.page_size !== undefined) qs.set('page_size', String(params.page_size))
      const query = qs.toString()
      return apiClient.get(`/meta-usage/calls${query ? `?${query}` : ''}`)
    },

    getDistinct: (): Promise<MetaUsageDistinctResponse> =>
      apiClient.get('/meta-usage/distinct'),
  },

  // User account management
  user: {
    deleteData: (): Promise<{ success: boolean; type: string; summary: Record<string, any> }> =>
      apiClient.delete('/user/data'),
    deleteAccount: (): Promise<{ success: boolean; type: string; summary: Record<string, any> }> =>
      apiClient.delete('/user/account'),
  },

  // Compartilhamento de packs entre usuarios (P3). NAO confundir com `shares`
  // (link publico com snapshot congelado) — aqui o dado permanece no silo do dono.
  packShares: {
    /**
     * Grafo de conflito cross-silo: pares de packs acessiveis que compartilham o
     * mesmo anuncio no mesmo dia entre DONOS diferentes. Alimenta o bloqueio de
     * selecao (camada 1) e o estado bloqueante (camada 3). Mesmo dono nunca conflita.
     */
    getConflicts: (
      packIds: string[],
      options?: { signal?: AbortSignal }
    ): Promise<{ success: boolean; pairs: [string, string][] }> => {
      const qs = new URLSearchParams()
      packIds.forEach((packId) => {
        if (packId) qs.append('pack_ids', packId)
      })
      return apiClient.get(`/pack-shares/conflicts?${qs.toString()}`, { signal: options?.signal })
    },
    /** Passo 1 do convite: e-mail EXATO -> (user_id, nome). 404 nunca; found=false. */
    lookupUser: (email: string): Promise<{ found: boolean; user_id?: string | null; display_name?: string | null }> =>
      apiClient.get(`/pack-shares/lookup?email=${encodeURIComponent(email)}`),
    /** Convidados de um pack. Só o dono enxerga (404 para os demais). */
    listShares: (packId: string): Promise<{ success: boolean; pack_id: string; shares: Array<{ id: string; grantee_id: string; display_name: string | null; role: 'editor' | 'viewer'; created_at: string; source_folder_id: string | null; source_folder_name: string | null }> }> =>
      apiClient.get(`/pack-shares/${packId}`),
    create: (packId: string, granteeId: string, role: 'editor' | 'viewer'): Promise<{ success: boolean }> =>
      apiClient.post(`/pack-shares/${packId}`, { grantee_id: granteeId, role }),
    updateRole: (packId: string, granteeId: string, role: 'editor' | 'viewer'): Promise<{ success: boolean }> =>
      apiClient.patch(`/pack-shares/${packId}/${granteeId}`, { role }),
    revoke: (packId: string, granteeId: string): Promise<{ success: boolean }> =>
      apiClient.delete(`/pack-shares/${packId}/${granteeId}`),
    /** Convidado sai do pack sem depender do dono. */
    leave: (packId: string): Promise<{ success: boolean }> =>
      apiClient.delete(`/pack-shares/${packId}/me`),
  },

  /**
   * Pastas da Biblioteca (migration 168). A pasta e de QUEM ORGANIZA, nao do
   * pack: nao ha pack_ids de contexto aqui como em /tags.
   *
   * Pasta compartilhada (migration 181), como no Drive: a lista traz tambem as pastas
   * compartilhadas com o usuario (a arvore do dono, com o papel dele em `access`), e o
   * editor age nelas pelas mesmas rotas. O banco transforma quem tem a pasta em acesso
   * por pack; por isso os gestos de pasta devolvem `access_changes`.
   */
  /**
   * Presets de critério (217). Usar num pack ou pasta copia o critério e VINCULA: os campos
   * que o preset define ficam travados, e editar o preset regrava em todos que o usam.
   */
  judgmentPresets: {
    list: (): Promise<{ presets: JudgmentPreset[] }> => apiClient.get('/judgment-presets'),
    create: (body: PresetBody & { name: string }): Promise<{ preset: JudgmentPreset }> =>
      apiClient.post('/judgment-presets', body),
    /** Troca o critério inteiro (e o nome) e regrava em quem usa. */
    update: (presetId: string, body: PresetBody & { name?: string }): Promise<{ preset: JudgmentPreset; folders: string[]; failed_folders: string[]; results: BulkPackJudgmentResult[] }> =>
      apiClient.patch(`/judgment-presets/${presetId}`, body),
    remove: (presetId: string): Promise<{ success: boolean }> => apiClient.delete(`/judgment-presets/${presetId}`),
    apply: (presetId: string, target: { pack_id: string } | { folder_id: string }): Promise<{ results: BulkPackJudgmentResult[] }> =>
      apiClient.post(`/judgment-presets/${presetId}/apply`, target),
    unlink: (target: { pack_id: string } | { folder_id: string }): Promise<{ success: boolean }> =>
      apiClient.post('/judgment-presets/unlink', target),
  },
  folders: {
    /** Pastas + vinculo {pack_id: folder_id} + quem tem cada pasta, na mesma resposta: a tela desenha uma vez so. */
    list: (options?: { signal?: AbortSignal }): Promise<{ success: boolean; folders: PackFolder[]; members: PackFolderMembers; folder_shares?: FolderShareEntry[]; direct_shares?: DirectShareEntry[] }> =>
      apiClient.get('/folders', { signal: options?.signal }),
    create: (name: string, packIds: string[] = [], parentId: string | null = null): Promise<{ success: boolean; folder: PackFolder; moved: number; access_changes?: FolderAccessChanges }> =>
      apiClient.post('/folders', { name, pack_ids: packIds, parent_id: parentId }),
    rename: (folderId: string, name: string): Promise<{ success: boolean; folder: PackFolder }> =>
      apiClient.patch(`/folders/${folderId}`, { name }),
    /** Desfaz: subpastas e packs sobem um nível. Devolve quanto subiu. */
    remove: (folderId: string): Promise<{ success: boolean; deleted: boolean; id: string; parent_id: string | null; folders_moved: number; packs_moved: number; access_changes?: FolderAccessChanges }> =>
      apiClient.delete(`/folders/${folderId}`),
    /** Muda o pai (null = raiz) e grava a ordem COMPLETA dos irmãos no destino — uma ida só. */
    place: (folderId: string, parentId: string | null, siblingIds: string[]): Promise<{ success: boolean; changed: number; parent_id: string | null; access_changes?: FolderAccessChanges; judgment_inherited?: BulkPackJudgmentResult[] | null; judgment_reconciled?: boolean; judgment_reconcile_failed?: boolean }> =>
      apiClient.post(`/folders/${folderId}/place`, { parent_id: parentId, sibling_ids: siblingIds }),
    /** `folderId` nulo tira os packs da pasta (voltam para soltos). */
    /** O critério guardado NA pasta (sem subir pelos pais): a edição da pasta parte dele. */
    getJudgment: (folderId: string): Promise<{ judgment: JudgmentGovernor['judgment'] | null; preset?: { id: string; name: string | null; owned: boolean; judgment: JudgmentGovernor['judgment'] } | null }> =>
      apiClient.get(`/folders/${folderId}/judgment`),
    /** Packs compartilhados dentro da pasta (e subpastas): com eles ela não pode definir critério (187). `name` nulo = pack que você não enxerga. */
    getJudgmentBlockers: (folderId: string): Promise<{ packs: Array<{ id: string; name: string | null }>; message: string | null }> =>
      apiClient.get(`/folders/${folderId}/judgment-blockers`),
    move: (packIds: string[], folderId: string | null): Promise<{ success: boolean; moved: number; folder_id: string | null; access_changes?: FolderAccessChanges; judgment_inherited?: BulkPackJudgmentResult[] | null }> =>
      apiClient.post('/folders/move', { pack_ids: packIds, folder_id: folderId }),
  },

  /**
   * Compartilhar uma PASTA (com subpastas e packs, de hoje e de depois). Só o dono da
   * pasta convida; quem recebe sai sozinho (`leave`). O convite reaproveita
   * `packShares.lookupUser` (e-mail exato).
   */
  folderShares: {
    /** Quem tem a pasta, o que ela cobre e o que vem herdado das pastas de cima. */
    list: (folderId: string): Promise<FolderShareDetail> =>
      apiClient.get(`/folder-shares/${folderId}`),
    create: (folderId: string, granteeId: string, role: 'editor' | 'viewer'): Promise<{ success: boolean; access_changes: FolderAccessChanges; absorbed: number; scope: FolderShareScope }> =>
      apiClient.post(`/folder-shares/${folderId}`, { grantee_id: granteeId, role }),
    updateRole: (folderId: string, granteeId: string, role: 'editor' | 'viewer'): Promise<{ success: boolean; access_changes: FolderAccessChanges }> =>
      apiClient.patch(`/folder-shares/${folderId}/${granteeId}`, { role }),
    revoke: (folderId: string, granteeId: string): Promise<{ success: boolean; access_changes: FolderAccessChanges }> =>
      apiClient.delete(`/folder-shares/${folderId}/${granteeId}`),
    /** Quem recebeu a pasta sai dela inteira (de um pack só dela, não dá: voltaria pela pasta). */
    leave: (folderId: string): Promise<{ success: boolean; left: boolean; access_changes: FolderAccessChanges }> =>
      apiClient.delete(`/folder-shares/${folderId}/me`),
  },

  /**
   * Tags de criativo. A marcacao e por `ad_name` (criativo), nunca por ad_id —
   * o mesmo criativo roda em dezenas de anuncios e a tag descreve o criativo.
   * As tags sao pessoais: num pack compartilhado cada um ve as suas.
   */
  tags: {
    /**
     * `packIds` nao e filtro: e o CONTEXTO que resolve o silo da tag (migration
     * 139). O backend deriva dele o dono do pack e o papel do ator. Sem ele, a
     * operacao cai no silo do proprio usuario — correto so para quem nao
     * compartilha nada.
     */
    list: (packIds: string[] = [], options?: { signal?: AbortSignal }): Promise<{ data: TagItem[] }> => {
      const qs = new URLSearchParams()
      packIds.forEach((id) => { if (id) qs.append('pack_ids', id) })
      const suffix = qs.toString() ? `?${qs.toString()}` : ''
      return apiClient.get(`/tags${suffix}`, { signal: options?.signal })
    },
    create: (name: string, color: string, packIds: string[] = []): Promise<{ data: TagItem }> =>
      apiClient.post('/tags', { name, color, pack_ids: packIds }),
    update: (tagId: string, patch: { name?: string; color?: string }, packIds: string[] = []): Promise<{ data: TagItem }> =>
      apiClient.patch(`/tags/${tagId}`, { ...patch, pack_ids: packIds }),
    remove: (tagId: string, packIds: string[] = []): Promise<{ deleted: boolean; id: string }> => {
      const qs = new URLSearchParams()
      packIds.forEach((id) => { if (id) qs.append('pack_ids', id) })
      const suffix = qs.toString() ? `?${qs.toString()}` : ''
      return apiClient.delete(`/tags/${tagId}${suffix}`)
    },
    /** Idempotente: reaplicar a mesma tag no mesmo criativo nao duplica nem falha. */
    assign: (tagIds: string[], adNames: string[], packIds: string[] = []): Promise<TagAssignResult> =>
      apiClient.post('/tags/assign', { tag_ids: tagIds, ad_names: adNames, pack_ids: packIds }),
    unassign: (tagIds: string[], adNames: string[], packIds: string[] = []): Promise<TagAssignResult> =>
      apiClient.post('/tags/unassign', { tag_ids: tagIds, ad_names: adNames, pack_ids: packIds }),
  },

  /**
   * Boards — views de agrupamento de criativos por regra.
   *
   * O board nao guarda quais criativos estao em cada grupo: guarda a REGRA. A
   * lista de criativos e derivada no cliente sobre o recorte (packs + periodo)
   * ativo no seletor global, entao nao ha nada aqui para "recalcular".
   */
  boards: {
    /** Uma chamada so: os grupos vem embutidos (teto de 30 boards x 20 grupos). */
    list: (options?: { signal?: AbortSignal }): Promise<{ data: BoardItem[] }> =>
      apiClient.get('/boards', { signal: options?.signal }),
    create: (name: string): Promise<{ data: BoardItem }> =>
      apiClient.post('/boards', { name }),
    update: (boardId: string, patch: { name?: string; position?: number }): Promise<{ data: BoardItem }> =>
      apiClient.patch(`/boards/${boardId}`, patch),
    /** Apaga board e grupos (cascade). Nenhum criativo e afetado. */
    remove: (boardId: string): Promise<{ deleted: boolean; id: string }> =>
      apiClient.delete(`/boards/${boardId}`),
    createGroup: (
      boardId: string,
      payload: { name: string; color?: string; rules?: unknown; sort_metric?: string; sort_direction?: string },
    ): Promise<{ data: BoardGroupItem }> =>
      apiClient.post(`/boards/${boardId}/groups`, payload),
    updateGroup: (
      boardId: string,
      groupId: string,
      patch: { name?: string; color?: string; rules?: unknown; position?: number; sort_metric?: string; sort_direction?: string },
    ): Promise<{ data: BoardGroupItem }> =>
      apiClient.patch(`/boards/${boardId}/groups/${groupId}`, patch),
    removeGroup: (boardId: string, groupId: string): Promise<{ deleted: boolean; id: string }> =>
      apiClient.delete(`/boards/${boardId}/groups/${groupId}`),
    reorderGroups: (boardId: string, groupIds: string[]): Promise<{ board_id: string; group_ids: string[] }> =>
      apiClient.post(`/boards/${boardId}/groups/reorder`, { group_ids: groupIds }),
  },

  // Google Sheets integration (ads enrichment)
  integrations: {
    google: {
      getAuthUrl: (state: string, redirectUri?: string): Promise<AuthUrlResponse> =>
        apiClient.post('/integrations/google/auth-url', {
          redirect_uri: redirectUri || env.FB_REDIRECT_URI,
          state,
        }),

      exchangeCode: (code: string, redirectUri: string, packId?: string): Promise<{ connection: { id: string; scopes?: string[] } }> =>
        apiClient.post('/integrations/google/callback', {
          code,
          redirect_uri: redirectUri,
          // Pack compartilhado (Opcao B): direciona a credencial ao silo do dono; o
          // backend valida dono|editor via assert_pack_role antes de gravar.
          ...(packId ? { pack_id: packId } : {}),
        }),

      listConnections: (): Promise<ListGoogleConnectionsResponse> =>
        apiClient.get('/integrations/google/connections'),

      deleteConnection: (connectionId: string): Promise<{ success: boolean }> =>
        apiClient.delete(`/integrations/google/connections/${encodeURIComponent(connectionId)}`),

      testConnection: (connectionId: string): Promise<{ valid: boolean; expired?: boolean; message?: string }> =>
        apiClient.get(`/integrations/google/connections/${encodeURIComponent(connectionId)}/test`),

      listSpreadsheets: (params?: { query?: string; page_size?: number; page_token?: string; connection_id?: string }): Promise<ListSpreadsheetsResponse> =>
        apiClient.get('/integrations/google/spreadsheets', { params }),

      listWorksheets: (spreadsheetId: string, connectionId?: string): Promise<ListWorksheetsResponse> =>
        apiClient.get(`/integrations/google/spreadsheets/${encodeURIComponent(spreadsheetId)}/worksheets`, {
          params: connectionId ? { connection_id: connectionId } : undefined,
        }),

      listColumns: (spreadsheetId: string, worksheetTitle: string, connectionId?: string): Promise<SheetColumnsResponse> =>
        apiClient.get(
          `/integrations/google/sheets/${encodeURIComponent(
            spreadsheetId,
          )}/worksheets/${encodeURIComponent(worksheetTitle)}/columns`,
          {
            params: connectionId ? { connection_id: connectionId } : undefined,
          },
        ),

      /** Lê só a coluna de data escolhida: formato provado + janela real da planilha. */
      probeDateColumn: (
        spreadsheetId: string,
        worksheetTitle: string,
        columnIndex: number,
        connectionId?: string,
      ): Promise<DateColumnProbe> =>
        apiClient.get(
          `/integrations/google/sheets/${encodeURIComponent(
            spreadsheetId,
          )}/worksheets/${encodeURIComponent(worksheetTitle)}/date-column-probe`,
          {
            params: {
              column_index: columnIndex,
              ...(connectionId ? { connection_id: connectionId } : {}),
            },
          },
        ),

      saveSheetIntegration: (payload: SheetIntegrationRequest): Promise<SaveSheetIntegrationResponse> =>
        apiClient.post('/integrations/google/ad-sheet-integrations', payload),

      startSyncJob: (integrationId: string): Promise<{ job_id: string }> =>
        apiClient.post(`/integrations/google/ad-sheet-integrations/${integrationId}/sync-job`),

      // Mesma configuração aplicada a N packs (cria onde não há, substitui onde há).
      // Só packs do próprio usuário; os demais voltam `skipped` / `not_owner`.
      saveSheetIntegrationsBulk: (payload: {
        pack_ids: string[]
        config: Omit<SheetIntegrationRequest, 'pack_id'>
        // ausente = não mexe no corte; null = limpa (mesma semântica do julgamento)
        mql_leadscore_min?: number | null
      }): Promise<BulkSheetIntegrationResponse> =>
        apiClient.post('/integrations/google/ad-sheet-integrations/bulk', payload),

      // Um job que sincroniza N integrações em série, lendo cada arquivo uma vez.
      // Acompanhamento pelo mesmo GET /sync-jobs/{id} (`getBulkSyncJobProgress`).
      startBulkSyncJob: (integrationIds: string[]): Promise<{ job_id: string; integration_ids: string[] }> =>
        apiClient.post('/integrations/google/ad-sheet-integrations/bulk-sync-job', { integration_ids: integrationIds }),

      getBulkSyncJobProgress: (jobId: string): Promise<BulkSheetSyncProgress> =>
        apiClient.get(`/integrations/google/sync-jobs/${encodeURIComponent(jobId)}`),

      getSyncJobProgress: (jobId: string): Promise<SheetSyncJobProgress> =>
        apiClient.get(`/integrations/google/sync-jobs/${encodeURIComponent(jobId)}`),

      listSheetIntegrations: (packId?: string): Promise<{ integrations: any[] }> =>
        apiClient.get('/integrations/google/ad-sheet-integrations', { params: packId ? { pack_id: packId } : {} }),

      /**
       * Reconfere no Drive o nome das planilhas vinculadas e devolve SÓ as que
       * mudaram. Roda em segundo plano na listagem de packs: o nome guardado só
       * era reconferido dentro do sync, então pack que parou de sincronizar
       * exibia para sempre o nome do último sync — e como o arquivo do Drive
       * costuma ser um só, renomeado a cada lançamento, o vínculo antigo aponta
       * para o conteúdo NOVO sem ninguém notar.
       *
       * Nunca falha do lado do servidor (200 com lista vazia no pior caso).
       */
      revalidateSheetNames: (): Promise<{ integrations: RevalidatedSheetName[] }> =>
        apiClient.post('/integrations/google/ad-sheet-integrations/revalidate-names'),

      /**
       * "Estou ciente": apaga a marca de renomeação sem exigir um sync. Quem
       * renomeou a planilha costuma ser o próprio usuário — obrigá-lo a
       * sincronizar só para calar o aviso transformaria o aviso em ruído.
       */
      dismissSheetRename: (integrationId: string): Promise<{ success: boolean }> =>
        apiClient.post(`/integrations/google/ad-sheet-integrations/${encodeURIComponent(integrationId)}/dismiss-rename`),

      /**
       * Prévia do que a desconexão vai apagar. Só conta, não altera nada — o
       * diálogo mostra estes números antes de o usuário confirmar.
       *
       * Apagar de verdade NÃO se pede por aqui: quem apaga é
       * `deleteSheetIntegration`, para que "sem planilha, sem leadscore" seja
       * garantia da rota e não uma ordem que a tela precisa lembrar de cumprir.
       */
      previewSheetEnrichmentClear: (integrationId: string): Promise<ClearEnrichmentResult> =>
        apiClient.post(
          `/integrations/google/ad-sheet-integrations/${encodeURIComponent(integrationId)}/clear-enrichment`,
          undefined,
          { params: { dry_run: true } },
        ),

      /** Desconecta a planilha e apaga o leadscore importado do pack, nesta ordem. */
      deleteSheetIntegration: (
        integrationId: string,
      ): Promise<{ success: boolean; rows_cleared: number }> =>
        apiClient.delete(`/integrations/google/ad-sheet-integrations/${encodeURIComponent(integrationId)}`),

      // 140: colunas vinculadas além do leadscore. Tipo e coluna não mudam (exclua e crie outro).
      updateSheetColumnMapping: (
        integrationId: string,
        mappingId: string,
        patch: { label?: string; mql_min?: number | null; position?: number },
      ): Promise<{ mapping: SheetColumnMapping }> =>
        apiClient.put(
          `/integrations/google/ad-sheet-integrations/${encodeURIComponent(integrationId)}/columns/${encodeURIComponent(mappingId)}`,
          patch,
        ),

      deleteSheetColumnMapping: (integrationId: string, mappingId: string): Promise<{ success: boolean; mapping_id: string }> =>
        apiClient.delete(
          `/integrations/google/ad-sheet-integrations/${encodeURIComponent(integrationId)}/columns/${encodeURIComponent(mappingId)}`,
        ),
    },
  },

  // Billing (Stripe)
  /**
   * Chat Analista (backend/app/routes/chat.py). Transporte job + polling: o
   * POST da mensagem devolve 202 com a linha `pending`; o cliente faz polling
   * em getMessage/listMessages ate sair de `pending`. Erros vem com `detail`
   * estruturado (`code` em ChatErrorDetailSchema).
   */
  // MCP do Hookify: tokens pessoais que o Claude/Cursor do cliente usa (backend: routes/mcp.py).
  mcp: {
    listTokens: (): Promise<{ tokens: McpToken[]; calls_today: number; daily_quota: number }> => apiClient.get('/mcp/tokens'),
    createToken: (name: string): Promise<McpToken & { token: string }> => apiClient.post('/mcp/tokens', { name }),
    revokeToken: (id: string): Promise<void> => apiClient.delete(`/mcp/tokens/${id}`),
  },
  chat: {
    status:(options?: { signal?: AbortSignal }): Promise<ChatStatusResponse> =>
      apiClient.get('/chat/status', { signal: options?.signal }),
    listConversations: (options?: { signal?: AbortSignal }): Promise<{ conversations: ChatConversation[] }> =>
      apiClient.get('/chat/conversations', { signal: options?.signal }),
    createConversation: (body: { pack_ids: string[]; action_type: string | null; focus_date_start: string; focus_date_stop: string }): Promise<ChatCreateConversationResponse> =>
      apiClient.post('/chat/conversations', body),
    getConversation: (conversationId: string, options?: { signal?: AbortSignal }): Promise<{ conversation: ChatConversation }> =>
      apiClient.get(`/chat/conversations/${conversationId}`, { signal: options?.signal }),
    // Campo ausente != campo nulo no backend: mandar SO o que muda (evento ou título).
    patchConversation: (conversationId: string, body: { action_type: string | null } | { title: string }): Promise<{ conversation: ChatConversation }> =>
      apiClient.patch(`/chat/conversations/${conversationId}`, body),
    listMessages: (conversationId: string, options?: { signal?: AbortSignal }): Promise<ChatMessagesResponse> =>
      apiClient.get(`/chat/conversations/${conversationId}/messages`, { signal: options?.signal }),
    getMessage: (conversationId: string, messageId: string, options?: { signal?: AbortSignal }): Promise<{ message: ChatMessage }> =>
      apiClient.get(`/chat/conversations/${conversationId}/messages/${messageId}`, { signal: options?.signal }),
    sendMessage: (conversationId: string, text: string, model?: string | null): Promise<ChatSendMessageResponse> =>
      apiClient.post(`/chat/conversations/${conversationId}/messages`, model ? { text, model } : { text }),
    cancelMessage: (conversationId: string, messageId: string): Promise<{ status: string; cancelling: boolean }> =>
      apiClient.post(`/chat/conversations/${conversationId}/messages/${messageId}/cancel`),
    // Grava a avaliação INTEIRA (nota + comentário); nota e texto nulos limpam.
    setFeedback: (conversationId: string, messageId: string, body: { rating: 1 | -1 | null; text: string | null }): Promise<{ message: ChatMessage }> =>
      apiClient.put(`/chat/conversations/${conversationId}/messages/${messageId}/feedback`, body),
  },

  billing: {
    createCheckoutSession: (
      plan: 'monthly' | 'annual',
      paymentMethod: 'card' | 'pix' = 'card'
    ): Promise<{ url: string }> =>
      apiClient.post('/billing/checkout-session', { plan, payment_method: paymentMethod }),

    createPortalSession: (): Promise<{ url: string }> =>
      apiClient.post('/billing/portal-session'),

    // Reconcilia a assinatura direto com a Stripe (recuperação de webhook perdido/atrasado)
    syncSubscription: (): Promise<{
      synced: boolean
      stripe_status?: string
      tier: 'standard' | 'insider' | 'admin'
    }> => apiClient.post('/billing/sync'),
  },

  // Shares (links públicos de criativos em stories — /s/[token])
  shares: {
    // Resolve mídia na Meta (cache-first) — pode demorar em links com muitos vídeos
    create: (payload: CreateSharePayload): Promise<CreateShareResponse> =>
      apiClient.post('/shares', payload, { timeout: 300000 }),

    list: (): Promise<{ shares: ShareSummary[] }> =>
      apiClient.get('/shares'),

    revoke: (shareId: string): Promise<{ ok: boolean }> =>
      apiClient.delete(`/shares/${encodeURIComponent(shareId)}`),
  },

  // Admin
  admin: {
    listUsers: (): Promise<AdminUser[]> =>
      apiClient.get('/admin/users'),

    updateUserTier: (userId: string, tier: 'standard' | 'insider' | 'admin'): Promise<AdminUser> =>
      apiClient.patch(`/admin/users/${userId}/tier`, { tier }),
  },
}

export interface AdminUser {
  user_id: string
  email: string
  name: string
  tier: 'standard' | 'insider' | 'admin'
  meta_email: string | null
  packs_count: number
  created_at: string | null
  expires_at: string | null
  updated_at: string | null
  granted_by: string | null
}
