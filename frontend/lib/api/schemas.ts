import { z } from 'zod'

// Facebook API Schemas - PRECISOS baseados nas respostas reais
export const FacebookUserSchema = z.object({
  id: z.string(),
  name: z.string(),
  email: z.string(),
  picture: z.object({
    data: z.object({
      url: z.string()
    }),
  }),
  adaccounts: z.array(z.lazy(() => FacebookAdAccountSchema)).optional(),
})

export const FacebookAdAccountSchema = z.object({
  id: z.string(),
  name: z.string(),
  connection_id: z.string().uuid().nullable().optional(),
  account_status: z.number(), // 1=ativo, 2=pausado, 101=ativo com restrições
  // Moeda da conta (ex.: BRL, USD, JPY) — fonte de verdade para exibição de valores;
  // NULL até o próximo /adaccounts/sync (contas conectadas antes da migration 091).
  currency: z.string().nullable().optional(),
  user_tasks: z.array(z.string()).optional(), // ["DRAFT", "ANALYZE", "ADVERTISE", "MANAGE"]
  instagram_accounts: z.array(z.object({
    username: z.string(),
    id: z.string(),
  })).optional(),
})

// Formato normalizado compatível com o antigo dataformatter.py (Streamlit)
// Observação: campos dinâmicos derivados de actions/conversions são aceitos via .passthrough()
export const FormattedAdSchema = z.object({

  // ** GET ADS **
  // Identificadores e nomes
  account_id: z.string(),
  ad_id: z.string(),
  ad_name: z.string(),
  adset_id: z.string(),
  adset_name: z.string(),
  campaign_id: z.string(),
  campaign_name: z.string(),

  // Métricas inteiras
  clicks: z.number().int(),
  impressions: z.number().int(),
  inline_link_clicks: z.number().int(),
  reach: z.number().int(),
  video_total_plays: z.number().int(),
  video_total_thruplays: z.number().int(),
  video_watched_p50: z.number().int(),
  // Métricas decimais
  spend: z.number(),
  cpm: z.number(),
  ctr: z.number(),
  frequency: z.number(),
  website_ctr: z.number().optional(),

  // Arrays de métricas
  actions: z.array(z.object({
    action_type: z.string(),
    value: z.number(),
  })),
  conversions: z.array(z.object({
    action_type: z.string(),
    value: z.number(),
  })).optional(),
  cost_per_conversion: z.array(z.object({
    action_type: z.string(),
    value: z.number(),
  })).optional(),
  video_play_curve_actions: z.array(z.number()),

  // Creative
  creative: z.object({
    id: z.string().optional(),
    actor_id: z.string().optional(),
    object_type: z.string().optional(),
    status: z.string().optional(),
    thumbnail_url: z.string().optional(),
    effective_object_story_id: z.string().optional(),
    instagram_permalink_url: z.string().optional(),

    video_id: z.string().optional(),
    effective_instagram_media_id: z.string().optional(),
    image_url: z.string().optional(),
    image_hash: z.string().optional(),
    body: z.string().optional(),
    call_to_action_type: z.string().optional(),
    title: z.string().optional(),
  }),

  // Videos associados (asset_feed_spec)
  primary_video_id: z.string().nullable().optional(),
  media_type: z.enum(['video', 'image', 'unknown']).nullable().optional(),
  adcreatives_videos_ids: z.array(z.string()).optional(),
  adcreatives_videos_thumbs: z.array(z.string()).optional(),

  // Derivadas
  connect_rate: z.number().optional(),
  profile_ctr: z.number().optional(),

  // Organização
  from_pack: z.string().optional(),

  // Dia do insight (time_increment=1)
  date: z.string().optional(),
}).passthrough()


// Request Schemas
export const FilterRuleSchema = z.object({
  field: z.string(),
  operator: z.enum(['CONTAIN', 'EQUAL', 'NOT_EQUAL', 'NOT_CONTAIN', 'STARTS_WITH', 'ENDS_WITH']),
  value: z.string(),
})

export const GetAdsRequestSchema = z.object({
  adaccount_id: z.string(),
  date_start: z.string(),
  date_stop: z.string(),
  level: z.enum(['campaign', 'adset', 'ad']).default('ad'),
  limit: z.number().min(1).max(1000).default(100),
  filters: z.array(FilterRuleSchema).default([]),
  name: z.string().optional(), // Nome do pack
  auto_refresh: z.boolean().optional(), // Preferência de auto-refresh
  today_local: z.string().optional(), // Dia lógico do usuário (YYYY-MM-DD) para last_refreshed_at
})

export const GetVideoSourceRequestSchema = z.object({
  video_id: z.string(),
  ig_media_id: z.string().optional(),
  actor_id: z.string().optional(),
  ad_id: z.string().optional(),
  video_owner_page_id: z.string().optional(),
  // Pack compartilhado: CSV. O backend resolve silo+credencial do DONO a partir daqui.
  pack_ids: z.string().optional(),
})

export const GetImageSourceRequestSchema = z.object({
  ad_id: z.string(),
  actor_id: z.string(),
  /** Pack compartilhado: CSV. */
  pack_ids: z.string().optional(),
})

export const GetImageSourceResponseSchema = z.object({
  image_url: z.string().nullable().optional(),
}).passthrough()

export const AuthTokenRequestSchema = z.object({
  code: z.string(),
  redirect_uri: z.string(),
})

// Response Schemas - PRECISOS baseados nas respostas reais
export const GetMeResponseSchema = FacebookUserSchema

// Backend retorna array direto de anúncios (insights enriquecidos)
export const GetAdsResponseSchema = z.array(FormattedAdSchema)

export const GetVideoSourceResponseSchema = z.object({
  video_id: z.string().optional(),
  source_url: z.string(),
  thumbnail_url: z.string().optional(),
  duration: z.number().optional(),
  video_owner_page_id: z.string().optional(),
}).passthrough()

// URLs de mídia por ad_name (export CSV) — vídeo (CDN assinada, perecível) e imagem em
// alta (permalink /ads/image, longa validade). expires_at diz até quando vale;
// video_id vem null para imagens.
export const MediaSourceUrlsBatchResponseSchema = z.object({
  results: z.record(
    z.string(),
    z.object({
      url: z.string().nullable(),
      expires_at: z.string().nullable(),
      video_id: z.string().nullable(),
      error: z.string().optional(),
    })
  ),
  resolved: z.number(),
  failed: z.number(),
  from_cache: z.number(),
})

export const AuthTokenResponseSchema = z.object({
  access_token: z.string(),
  token_type: z.string(),
  expires_in: z.number().nullable().optional(), // Pode ser null
  user_info: FacebookUserSchema.optional(), // Dados do usuário incluídos na resposta
})

export const AuthUrlResponseSchema = z.object({
  auth_url: z.string(),
})

// ========== Meta Status Update (pause/resume) ==========
export const UpdateEntityStatusRequestSchema = z.object({
  status: z.enum(["PAUSED", "ACTIVE"]),
})

export const UpdateEntityStatusResponseSchema = z.object({
  success: z.boolean(),
  entity_id: z.string(),
  entity_type: z.enum(["ad", "adset", "campaign"]),
  status: z.enum(["PAUSED", "ACTIVE"]),
  // effective_status real relido do Meta após a escrita (verify). Pode ser ACTIVE, PAUSED,
  // ADSET_PAUSED, CAMPAIGN_PAUSED etc. A UI deve refletir isto, não o status pedido.
  effective_status: z.string().nullish(),
})

export const BatchStatusResponseSchema = z.object({
  success: z.boolean(),
  updated_ids: z.array(z.string()),
  failed_ids: z.array(z.string()),
  total: z.number(),
  // ad_id → motivo ("adset" | "campaign"): ativações em lote bloqueadas por pausa herdada
  // de um pai (ativar o próprio ad não retomaria a entrega).
  blocked: z.record(z.string(), z.string()).default({}),
  // ad_id → effective_status REAL relido do Meta após a escrita (verify). Preferir isto ao
  // status pedido na hora de patchar caches.
  statuses: z.record(z.string(), z.string()).default({}),
})

export const StatusSyncResponseSchema = z.object({
  synced: z.array(z.string()),
  skipped: z.array(z.string()),
  failed: z.array(z.string()),
  ads_covered: z.number(),
  // Quantos ads tiveram o status de fato alterado no banco (0 = sincronizou, nada mudou).
  // Opcional: backend antigo não manda — sem o campo, o cliente assume "pode ter mudado".
  changed_ads: z.number().optional(),
  // Idem para conjuntos/campanhas (parent_entities: status + orçamento).
  changed_parents: z.number().optional(),
})

export const UpdateEntityBudgetResponseSchema = z.object({
  success: z.boolean(),
  // true = valor pedido já era o vigente; nada foi escrito no Meta.
  noop: z.boolean(),
  // false = write ok mas o read-back falhou: budgets abaixo vêm null e o cache local
  // NÃO foi atualizado (próximo sync corrige) — a UI deve manter o valor otimista com cautela.
  verified: z.boolean(),
  entity_type: z.enum(["adset", "campaign"]),
  entity_id: z.string(),
  // Budgets RELIDOS do Meta após a escrita (verify), em SUBUNIDADE da moeda da conta.
  daily_budget: z.number().nullable(),
  lifetime_budget: z.number().nullable(),
})

// Type exports
export type FacebookUser = z.infer<typeof FacebookUserSchema>
export type FacebookAdAccount = z.infer<typeof FacebookAdAccountSchema>
export type FormattedAd = z.infer<typeof FormattedAdSchema>
export type FacebookVideoSource = z.infer<typeof GetVideoSourceResponseSchema>

export type FilterRule = z.infer<typeof FilterRuleSchema>
export type GetAdsRequest = z.infer<typeof GetAdsRequestSchema>
export type GetVideoSourceRequest = z.infer<typeof GetVideoSourceRequestSchema>
export type GetImageSourceRequest = z.infer<typeof GetImageSourceRequestSchema>
export type AuthTokenRequest = z.infer<typeof AuthTokenRequestSchema>

export type GetMeResponse = z.infer<typeof GetMeResponseSchema>
export type GetAdsResponse = z.infer<typeof GetAdsResponseSchema>
export type GetVideoSourceResponse = z.infer<typeof GetVideoSourceResponseSchema>
export type MediaSourceUrlsBatchResponse = z.infer<typeof MediaSourceUrlsBatchResponseSchema>
export type GetImageSourceResponse = z.infer<typeof GetImageSourceResponseSchema>
export type AuthTokenResponse = z.infer<typeof AuthTokenResponseSchema>
export type AuthUrlResponse = z.infer<typeof AuthUrlResponseSchema>
export type UpdateEntityStatusRequest = z.infer<typeof UpdateEntityStatusRequestSchema>
export type UpdateEntityStatusResponse = z.infer<typeof UpdateEntityStatusResponseSchema>
export type BatchStatusResponse = z.infer<typeof BatchStatusResponseSchema>
export type StatusSyncResponse = z.infer<typeof StatusSyncResponseSchema>
export type UpdateEntityBudgetResponse = z.infer<typeof UpdateEntityBudgetResponseSchema>

// ========== Google Sheets Integration Schemas ==========

export const SpreadsheetItemSchema = z.object({
  id: z.string(),
  name: z.string(),
  modified_time: z.string().nullable().optional(),
  web_view_link: z.string().nullable().optional(),
})

export const ListSpreadsheetsResponseSchema = z.object({
  spreadsheets: z.array(SpreadsheetItemSchema),
  next_page_token: z.string().nullable().optional(),
})

export const WorksheetItemSchema = z.object({
  id: z.number(),
  title: z.string(),
  index: z.number(),
  sheet_type: z.string(),
})

export const ListWorksheetsResponseSchema = z.object({
  worksheets: z.array(WorksheetItemSchema),
})

export const GoogleConnectionSchema = z.object({
  id: z.string(),
  google_user_id: z.string().nullable().optional(),
  google_email: z.string().nullable().optional(),
  google_name: z.string().nullable().optional(),
  scopes: z.array(z.string()).nullable().optional(),
  created_at: z.string().nullable().optional(),
  updated_at: z.string().nullable().optional(),
})

export const ListGoogleConnectionsResponseSchema = z.object({
  connections: z.array(GoogleConnectionSchema),
})

export const ColumnWithIndexSchema = z.object({
  name: z.string(),
  index: z.number(),
  label: z.string(),
})

export const SheetColumnsResponseSchema = z.object({
  columns: z.array(z.string()),
  duplicates: z.record(z.string(), z.array(z.number())).optional().default({}),
  sampleRows: z.array(z.array(z.string())).optional().default([]),
  columnsWithIndices: z.array(ColumnWithIndexSchema).optional().default([]),
})

// ── Colunas vinculadas da planilha além do leadscore (migration 140) ─────────
// Um VÍNCULO = "a coluna N desta planilha entra no app com este rótulo e este
// tipo". O `id` é a chave estável da coluna no app (`custom:<id>:<faceta>`):
// renomear o cabeçalho na planilha não quebra regra, preferência nem Board.
// `kind` é decisão de mão única (errou: exclui e cria outro).
export const SheetColumnKindSchema = z.enum(["leadscore", "number", "category"])
export type SheetColumnKind = z.infer<typeof SheetColumnKindSchema>

export const SheetColumnMappingSchema = z.object({
  id: z.string(),
  integration_id: z.string(),
  column_index: z.number(),
  column_name: z.string().optional().default(""),
  label: z.string(),
  kind: SheetColumnKindSchema,
  // leadscore: { mql_min: number }. Demais: {}
  config: z.object({ mql_min: z.number().nullable().optional() }).passthrough().optional().default({}),
  position: z.number().optional().default(0),
  created_at: z.string().nullable().optional(),
  updated_at: z.string().nullable().optional(),
})
export type SheetColumnMapping = z.infer<typeof SheetColumnMappingSchema>

// Entrada de um vínculo no save da integração: `id` presente = editar (só rótulo,
// corte e ordem); ausente = criar.
export const SheetColumnMappingInputSchema = z.object({
  id: z.string().optional().nullable(),
  column_index: z.number(),
  column_name: z.string().optional(),
  label: z.string(),
  kind: SheetColumnKindSchema,
  mql_min: z.number().optional().nullable(),
  position: z.number().optional().nullable(),
})
export type SheetColumnMappingInput = z.infer<typeof SheetColumnMappingInputSchema>

export const SheetIntegrationRequestSchema = z.object({
  spreadsheet_id: z.string(),
  worksheet_title: z.string(),
  ad_id_column: z.string(),
  date_column: z.string(),
  date_format: z.enum(["DD/MM/YYYY", "MM/DD/YYYY"]),
  leadscore_column: z.string(),
  // Índices explícitos quando há headers duplicados (0-based)
  ad_id_column_index: z.number().optional().nullable(),
  date_column_index: z.number().optional().nullable(),
  leadscore_column_index: z.number().optional().nullable(),
  // Quando presente, a integração é específica daquele pack (booster por pack)
  pack_id: z.string().optional().nullable(),
  // ID da conexão Google específica a usar para esta integração
  connection_id: z.string().optional().nullable(),
  // 140: conjunto DESEJADO de colunas vinculadas. Ausente = não mexe; lista (mesmo
  // vazia) = reconcilia (atualiza por id, cria os sem id, exclui os que ficaram fora).
  column_mappings: z.array(SheetColumnMappingInputSchema).optional().nullable(),
})

export const SheetIntegrationSchema = z.object({
  id: z.string(),
  owner_id: z.string(),
  pack_id: z.string().nullable().optional(),
  spreadsheet_id: z.string(),
  worksheet_title: z.string(),
  ad_id_column: z.string(),
  date_column: z.string(),
  date_format: z.string().nullable().optional(),
  leadscore_column: z.string().nullable().optional(),
  spreadsheet_name: z.string().nullable().optional(),
  spreadsheet_renamed_from: z.string().nullable().optional(),
  last_synced_at: z.string().nullable().optional(),
  last_sync_status: z.string().nullable().optional(),
  last_successful_sync_at: z.string().nullable().optional(),
  // 140: colunas vinculadas (lista vazia quando não há)
  column_mappings: z.array(SheetColumnMappingSchema).optional(),
}).passthrough()

/**
 * 147: um vínculo cujo nome de planilha mudou no Drive desde a última conferência.
 * A rota de revalidação devolve SÓ os alterados — o que permite à tela aplicar um
 * patch cirúrgico em vez de repintar a lista inteira de packs a cada carregamento.
 */
export const RevalidatedSheetNameSchema = z.object({
  integration_id: z.string(),
  pack_id: z.string().nullable().optional(),
  spreadsheet_name: z.string(),
  spreadsheet_renamed_from: z.string().nullable().optional(),
})

export type RevalidatedSheetName = z.infer<typeof RevalidatedSheetNameSchema>

/**
 * Sondagem da coluna de data escolhida no wizard. Fato sobre a PLANILHA apenas —
 * a comparação com o período do pack é feita no cliente, que já tem as datas do pack.
 *
 * `format_verdict` é prova, não palpite: "DD/MM/YYYY"/"MM/DD/YYYY" só saem quando
 * algum valor tem um componente > 12 (que só pode ser dia). "ambiguous" = toda data
 * cai entre os dias 1 e 12; "conflicting" = há evidência dos dois formatos na mesma
 * coluna; "unreadable" = nenhuma célula tem a forma a/b/c; "empty" = coluna vazia.
 */
export const DateColumnProbeSchema = z.object({
  total_cells: z.number(),
  non_empty_cells: z.number(),
  readable_cells: z.number(),
  format_verdict: z.enum(["DD/MM/YYYY", "MM/DD/YYYY", "ambiguous", "conflicting", "unreadable", "empty"]),
  resolved_format: z.enum(["DD/MM/YYYY", "MM/DD/YYYY"]).nullable(),
  evidence_dd_mm: z.number(),
  evidence_mm_dd: z.number(),
  unparseable_samples: z.array(z.string()).default([]),
  date_min: z.string().nullable(),
  date_max: z.string().nullable(),
})
export type DateColumnProbe = z.infer<typeof DateColumnProbeSchema>

/**
 * Resultado de limpar o leadscore importado de um pack. `dry_run` é a prévia:
 * conta com EXATAMENTE o mesmo predicado que a execução usa.
 *
 * `rows_shared_with_other_packs` é o número que precisa ser lido antes de
 * confirmar: leadscore mora na linha do anúncio-dia, não no par (pack, linha),
 * então um dia que também pertence a outro pack perde o leadscore lá também.
 */
export const ClearEnrichmentResultSchema = z.object({
  status: z.string(),
  dry_run: z.boolean(),
  rows_matched: z.number(),
  rows_with_leadscore: z.number(),
  rows_with_custom: z.number(),
  rows_cleared: z.number(),
  rows_shared_with_other_packs: z.number().optional().default(0),
  other_packs_affected: z.number().optional().default(0),
})
export type ClearEnrichmentResult = z.infer<typeof ClearEnrichmentResultSchema>

export const SaveSheetIntegrationResponseSchema = z.object({
  integration: SheetIntegrationSchema,
})

// 140: o que o sync fez com cada coluna vinculada (valores lidos, células puladas,
// motivo quando a coluna inteira foi ignorada, ex.: categoria acima do teto)
export const SheetSyncCustomColumnReportSchema = z.object({
  label: z.string().nullable().optional(),
  kind: z.string().nullable().optional(),
  values: z.number().optional().default(0),
  skipped: z.number().optional().default(0),
  invalid_reason: z.string().nullable().optional(),
})
export type SheetSyncCustomColumnReport = z.infer<typeof SheetSyncCustomColumnReportSchema>

export const SheetSyncStatsSchema = z.object({
  processed_rows: z.number(),
  updated_rows: z.number(),
  skipped_no_match: z.number(),
  skipped_invalid: z.number(),
  utilized_sheet_rows: z.number().optional(),
  skipped_sheet_rows: z.number().optional(),
  matched_unique_pairs: z.number().optional(),
  ids_not_found_count: z.number().optional(),
  ids_out_of_pack_count: z.number().optional(),
  total_update_queries: z.number().optional(),
  integration_status_updated: z.boolean().optional(),
  // Desfecho do sync. "no_match" = rodou inteiro e nao aplicou nada — nem erro
  // (nada quebrou) nem sucesso (nada entrou). "empty" = planilha sem linha valida.
  sync_outcome: z.enum(["success", "no_match", "empty"]).nullable().optional(),
  outcome_reason: z.string().nullable().optional(),
  outcome_message: z.string().nullable().optional(),
  sheet_date_min: z.string().nullable().optional(),
  sheet_date_max: z.string().nullable().optional(),
  pack_date_start: z.string().nullable().optional(),
  pack_date_stop: z.string().nullable().optional(),
  /** Nome atual e, quando renomeada na origem desde o último sync, o nome anterior. */
  spreadsheet_name: z.string().nullable().optional(),
  spreadsheet_renamed_from: z.string().nullable().optional(),
  // 140: relatório por coluna vinculada
  custom_columns: z.record(z.string(), SheetSyncCustomColumnReportSchema).optional(),
})

export const SheetSyncJobProgressSchema = z.object({
  status: z.enum(["processing", "persisting", "completed", "failed", "cancelled"]),
  progress: z.number(),
  message: z.string(),
  details: z.record(z.any()).optional(),
  stats: z.object({
    rows_read: z.number().optional(),
    rows_processed: z.number().optional(),
    rows_updated: z.number().optional(),
    rows_skipped: z.number().optional(),
    unique_ad_date_pairs: z.number().optional(),
    total_update_queries: z.number().optional(),
    // Parcelas separadas de rows_skipped (o resumo as distingue)
    skipped_invalid: z.number().optional(),
    skipped_no_match: z.number().optional(),
    ids_not_found_count: z.number().nullable().optional(),
    ids_out_of_pack_count: z.number().nullable().optional(),
    custom_columns: z.record(z.string(), SheetSyncCustomColumnReportSchema).optional(),
    sync_outcome: z.enum(["success", "no_match", "empty"]).nullable().optional(),
    outcome_reason: z.string().nullable().optional(),
    outcome_message: z.string().nullable().optional(),
    sheet_date_min: z.string().nullable().optional(),
    sheet_date_max: z.string().nullable().optional(),
    pack_date_start: z.string().nullable().optional(),
    pack_date_stop: z.string().nullable().optional(),
    spreadsheet_name: z.string().nullable().optional(),
    spreadsheet_renamed_from: z.string().nullable().optional(),
  }).optional(),
  result_count: z.number().optional(),
})

export type SheetSyncJobProgress = z.infer<typeof SheetSyncJobProgressSchema>

export const SheetSyncResponseSchema = z.object({
  status: z.literal('ok'),
  stats: SheetSyncStatsSchema,
})

export type SpreadsheetItem = z.infer<typeof SpreadsheetItemSchema>
export type ListSpreadsheetsResponse = z.infer<typeof ListSpreadsheetsResponseSchema>
export type WorksheetItem = z.infer<typeof WorksheetItemSchema>
export type ListWorksheetsResponse = z.infer<typeof ListWorksheetsResponseSchema>
export type GoogleConnection = z.infer<typeof GoogleConnectionSchema>
export type ListGoogleConnectionsResponse = z.infer<typeof ListGoogleConnectionsResponseSchema>
export type SheetColumnsResponse = z.infer<typeof SheetColumnsResponseSchema>
export type SheetIntegrationRequest = z.infer<typeof SheetIntegrationRequestSchema>
export type SheetIntegration = z.infer<typeof SheetIntegrationSchema>
export type SaveSheetIntegrationResponse = z.infer<typeof SaveSheetIntegrationResponseSchema>
export type SheetSyncStats = z.infer<typeof SheetSyncStatsSchema>
export type SheetSyncResponse = z.infer<typeof SheetSyncResponseSchema>

// ========== Analytics Schemas ==========
// Estes schemas representam o snapshot agregado de performance de anúncios
// retornado pelo endpoint histórico `/analytics/rankings` (também exposto como
// `/analytics/ad-performance`). O nome "Rankings" é mantido por compatibilidade,
// mas em código novo prefira os aliases AdPerformance* exportados abaixo.
export const RankingsFiltersSchema = z.object({
  adaccount_ids: z.array(z.string()).optional(),
  campaign_name_contains: z.string().optional(),
  adset_name_contains: z.string().optional(),
  ad_name_contains: z.string().optional(),
  campaign_id: z.string().optional(),
})

export const RankingsRequestSchema = z.object({
  date_start: z.string(),
  date_stop: z.string(),
  group_by: z.enum(['ad_id', 'ad_name', 'adset_id', 'campaign_id']).default('ad_id'),
  action_type: z.string().optional(),
  order_by: z.string().optional(),
  limit: z.number().optional(),
  filters: RankingsFiltersSchema.optional(),
  pack_ids: z.array(z.string()).optional(),
  include_series: z.boolean().optional(),
  include_leadscore: z.boolean().optional(),
  // 140: liga custom_histograms nas linhas. Só quando algum pack selecionado tem vínculo.
  include_custom: z.boolean().optional(),
  series_window: z.number().optional(),
  offset: z.number().int().nonnegative().optional(),
  include_available_conversion_types: z.boolean().optional(),
})

// Schema centralizado para séries de métricas diárias (sparklines)
// Mantém compatibilidade com o backend (`analytics.get_rankings`, `get_rankings_children`,
// `get_ad_details`) e aceita campos extras futuros via .passthrough()
const RankingsSeriesSchema = z.object({
  axis: z.array(z.string()),
  hook: z.array(z.number().nullable()),
  scroll_stop: z.array(z.number().nullable()).optional(),
  hold_rate: z.array(z.number().nullable()).optional(),
  video_watched_p50: z.array(z.number().nullable()).optional(),
  video_watched_p75: z.array(z.number().nullable()).optional(),
  plays: z.array(z.number().nullable()).optional(),
  thruplays: z.array(z.number().nullable()).optional(),
  reach: z.array(z.number().nullable()).optional(),
  spend: z.array(z.number().nullable()),
  clicks: z.array(z.number().nullable()).optional(),
  inline_link_clicks: z.array(z.number().nullable()).optional(),
  ctr: z.array(z.number().nullable()),
  connect_rate: z.array(z.number().nullable()),
  lpv: z.array(z.number().nullable()), // lpv por dia para calcular page_conv dinamicamente
  impressions: z.array(z.number().nullable()),
  cpm: z.array(z.number().nullable()),
  cpc: z.array(z.number().nullable()).optional(),
  cplc: z.array(z.number().nullable()).optional(),
  // CPMQL diário (calculado no backend usando leadscore_values por dia + o corte de MQL do PACK; null quando não há corte definido)
  // Opcional para manter compatibilidade com backends antigos.
  cpmql: z.array(z.number().nullable()).optional(),
  // Leadscore médio diário (calculado no backend usando leadscore_values por dia). Opcional
  // para manter compatibilidade com backends antigos.
  leadscore_avg: z.array(z.number().nullable()).optional(),
  // Taxa de qualificação diária (MQLs / total de leads, escala 0-1). Opcional pelo mesmo motivo.
  mql_rate: z.array(z.number().nullable()).optional(),
  website_ctr: z.array(z.number().nullable()),
  conversions: z.array(z.record(z.string(), z.number())), // conversions por dia para calcular results/cpr/page_conv dinamicamente
}).passthrough();

/** Tag como ela viaja dentro de uma linha do Manager (subconjunto de TagItem). */
export const RankingsRowTagSchema = z.object({
  id: z.string(),
  name: z.string(),
  color: z.string().nullable().optional(),
})
export type RankingsRowTag = z.infer<typeof RankingsRowTagSchema>

/** Tag no CRUD: inclui slug e uso, que a linha do Manager não carrega. */
export const TagItemSchema = z.object({
  id: z.string(),
  name: z.string(),
  slug: z.string().nullable().optional(),
  color: z.string().nullable().optional(),
  created_at: z.string().nullable().optional(),
  usage_count: z.number().optional(),
})
export type TagItem = z.infer<typeof TagItemSchema>

/** Grupo de um Board. `rules` é a árvore avaliada no cliente (lib/boards). */
export const BoardGroupSchema = z.object({
  id: z.string(),
  board_id: z.string(),
  name: z.string(),
  color: z.string(),
  position: z.number(),
  // jsonb livre do ponto de vista do banco — normalizeBoardRules dá forma antes de avaliar.
  rules: z.any(),
  sort_metric: z.string(),
  sort_direction: z.enum(["asc", "desc"]),
})
export type BoardGroupItem = z.infer<typeof BoardGroupSchema>

/** Board = lente de agrupamento. Não guarda pack nem período: o recorte é o global. */
export const BoardSchema = z.object({
  id: z.string(),
  name: z.string(),
  position: z.number(),
  created_at: z.string().nullable().optional(),
  updated_at: z.string().nullable().optional(),
  groups: z.array(BoardGroupSchema).default([]),
})
export type BoardItem = z.infer<typeof BoardSchema>

export interface TagAssignResult {
  tag_ids: string[]
  ad_names: number
  pairs?: number
  removed?: number
}

export const RankingsItemSchema = z.object({
  group_key: z.string().nullable().optional(),
  unique_id: z.string().nullable().optional(),
  account_id: z.string().nullable().optional(),
  // Procedência da linha (migration 093). account_id acima é o do REPRESENTANTE do grupo (ad de
  // maior impressões) e mente quando o grupo mistura contas — na aba "Por anúncio", ~14% das
  // linhas agregam mais de uma conta. Prefira account_ids para exibir conta.
  account_ids: z.array(z.string()).nullable().optional(),
  // Packs de onde vieram as métricas da linha, restritos aos packs selecionados. Multi-valorado
  // por natureza (~17% das linhas da aba "Por anúncio" reúnem ads de packs diferentes), ainda que
  // um ad individual, nos dados atuais, pertença sempre a um único pack.
  pack_ids: z.array(z.string()).nullable().optional(),
  // Campanhas e conjuntos de ONDE vieram as métricas da linha (migration 136).
  // `campaign_id`/`campaign_name` logo abaixo são do REPRESENTANTE e mentem quando o
  // grupo mistura pais — 22% dos criativos rodam em mais de uma campanha (medido).
  // Para filtrar, use estes: a pergunta é "ALGUMA campanha do criativo é X".
  campaign_ids: z.array(z.string()).nullable().optional(),
  adset_ids: z.array(z.string()).nullable().optional(),
  // Data de CRIACAO do anuncio no Meta (migration 115), ISO8601. Numa linha agregada e o MIN
  // do grupo ("quando este anuncio estreou"). NAO e inicio de veiculacao — o Meta nao expoe
  // esse campo — nem ads.created_at, que e a data do primeiro sync neste banco.
  // null = ad ainda nao ressincronizado desde a 115.
  meta_created_time: z.string().nullable().optional(),
  campaign_id: z.string().nullable().optional(),
  campaign_name: z.string().nullable().optional(),
  adset_id: z.string().nullable().optional(),
  adset_name: z.string().nullable().optional(),
  ad_id: z.string().nullable().optional(),
  ad_name: z.string().nullable().optional(),
  status_resolved: z.boolean().optional(),
  effective_status: z.string().nullable().optional(), // Status do anúncio (ACTIVE, PAUSED, ARCHIVED, etc.)
  active_count: z.number().nullable().optional(), // Quantidade de anúncios ativos no grupo (por anúncio / por conjunto)
  // POR QUE o grupo está parado (migration 138): quantos anúncios em cada motivo.
  // Só vêm nas abas que AGREGAM anúncios (criativos e anúncios) — em conjunto e
  // campanha a linha é a própria entidade e o status dela vem de `parent_entities`.
  // A ausência é o sinal que o avaliador usa; declarar aqui é obrigatório porque
  // este schema não tem `.passthrough()`.
  paused_self_count: z.number().nullable().optional(),
  adset_paused_count: z.number().nullable().optional(),
  campaign_paused_count: z.number().nullable().optional(),
  // Orçamento (abas por-conjunto/por-campanha, read-only): budget da PRÓPRIA entidade da
  // linha em SUBUNIDADE da moeda da conta (ex.: R$ 150,00 → 15000). NULL com budget_mode
  // preenchido = budget vive no outro nível (CBO/ABO); tudo NULL = ainda não sincronizado.
  budget_daily: z.number().nullable().optional(),
  budget_lifetime: z.number().nullable().optional(),
  budget_mode: z.string().nullable().optional(), // 'cbo' | 'abo' | 'abo_shared' (sempre da campanha)
  budget_currency: z.string().nullable().optional(), // moeda da conta (ad_accounts.currency)
  impressions: z.number(),
  clicks: z.number(),
  inline_link_clicks: z.number(),
  spend: z.number(),
  lpv: z.number(),
  plays: z.number(),
  video_total_thruplays: z.number().optional(), // Total de thruplays agregado
  hook: z.number(),
  hold_rate: z.number().optional(),
  video_watched_p50: z.number().optional(),
  video_watched_p75: z.number().optional(),
  scroll_stop: z.number().optional(),
  ctr: z.number(),
  connect_rate: z.number(),
  cpm: z.number(),
  cpc: z.number().nullable().optional(),
  cplc: z.number().nullable().optional(),
  reach: z.number().optional(),
  frequency: z.number().nullable().optional(),
  leadscore_values: z.array(z.number()).optional(), // Array agregado (telas de detalhe; ad_metrics cru)
  leadscore_histogram: z.record(z.string(), z.number()).optional(), // {score: quantidade} — RPC do Manager (migration 130); expandido em normalizeLeadscoreValues
  // 140: {mapping_id: {valor: quantidade}} das colunas vinculadas da planilha.
  // {} quando o request não pediu (include_custom=false) ou o grupo não tem dado.
  custom_histograms: z.record(z.string(), z.record(z.string(), z.number())).optional(),
  conversions: z.record(z.string(), z.number()), // {action_type: total_value} para calcular results/cpr/page_conv no frontend
  ad_count: z.number(),
  thumbnail: z.string().nullable().optional(),
  thumb_storage_path: z.string().nullable().optional(),
  adcreatives_videos_thumbs: z.array(z.string()).nullable().optional(), // Array de thumbnails dos vídeos do adcreative
  video_play_curve_actions: z.array(z.number()).nullable().optional(), // Curva de retenção agregada (ponderada por plays)
  // Tags do CRIATIVO (migration 116/117). Vem preenchida nos agrupamentos por
  // criativo e por anúncio; nas abas por-conjunto/por-campanha vem sempre [],
  // porque a tag do representante descreveria o grupo errado.
  // Atenção: RankingsItemSchema não tem .passthrough() — chave que não estiver
  // declarada aqui é silenciosamente removida no parse.
  tags: z.array(RankingsRowTagSchema).optional(),
  has_transcription: z.boolean().optional(),
  // 142: por que este vídeo NÃO tem transcrição. `false` em has_transcription juntava
  // "ainda não transcrito" (acionável) com "sem áudio detectável" (falha permanente) —
  // e a UI acabava oferecendo uma transcrição que o backend sempre recusaria.
  transcription_no_audio: z.boolean().optional(),
  media_type: z.enum(["video", "image", "unknown"]).nullable().optional(),
  series: z
    .lazy(() => RankingsSeriesSchema)
    .nullable()
    .optional(),
})

export const RankingsResponseSchema = z.object({
  data: z.array(RankingsItemSchema),
  available_conversion_types: z.array(z.string()).optional(),
  // Dicionário id → nome dos pais citados nas linhas DESTA página (migration 136).
  // O nome não viaja por linha: com 7,5 campanhas por criativo em média, o mesmo
  // nome apareceria milhares de vezes. Quem resolve id → nome é o avaliador de
  // regra (`RuleEvaluationContext.names`) e o seletor de Campanha/Conjunto.
  names: z
    .object({
      campaigns: z.record(z.string(), z.string()).optional(),
      adsets: z.record(z.string(), z.string()).optional(),
    })
    .optional(),
  averages: z
    .object({
      hook: z.number(),
      hold_rate: z.number().optional(),
      video_watched_p50: z.number().optional(),
      video_watched_p75: z.number().optional(),
      scroll_stop: z.number(),
      ctr: z.number(),
      website_ctr: z.number(),
      connect_rate: z.number(),
      cpm: z.number(),
      cpc: z.number().optional(),
      cplc: z.number().optional(),
      per_action_type: z.record(
        z.string(),
        z.object({
          results: z.number(),
          cpr: z.number(),
          page_conv: z.number(),
        })
      ),
    })
    .optional(),
  header_aggregates: z
    .object({
      sums: z
        .object({
          spend: z.number().optional(),
          results: z.number().optional(),
          mqls: z.number().nullable().optional(),
        })
        .optional(),
      weighted_averages: z
        .object({
          hook: z.number().optional(),
          scroll_stop: z.number().optional(),
          ctr: z.number().optional(),
          website_ctr: z.number().optional(),
          connect_rate: z.number().optional(),
          cpm: z.number().optional(),
          cpc: z.number().optional(),
          cplc: z.number().optional(),
          page_conv: z.number().optional(),
        })
        .optional(),
    })
    .optional(),
  pagination: z
    .object({
      limit: z.number().int().nonnegative(),
      offset: z.number().int().nonnegative(),
      total: z.number().int().nonnegative(),
      has_more: z.boolean(),
    })
    .optional(),
})

export const RankingsSeriesRequestSchema = z.object({
  date_start: z.string(),
  date_stop: z.string(),
  group_by: z.enum(['ad_id', 'ad_name', 'adset_id', 'campaign_id']).default('ad_id'),
  action_type: z.string().optional(),
  pack_ids: z.array(z.string()).optional(),
  filters: RankingsFiltersSchema.optional(),
  group_keys: z.array(z.string()),
  window: z.number().int().min(1).max(30).optional(),
})

export const RankingsSeriesResponseSchema = z.object({
  series_by_group: z.record(z.string(), RankingsSeriesSchema),
  window: z.number().optional(),
})

export const RankingsRetentionRequestSchema = z.object({
  date_start: z.string(),
  date_stop: z.string(),
  group_by: z.enum(['ad_id', 'ad_name', 'adset_id', 'campaign_id']).default('ad_id'),
  pack_ids: z.array(z.string()).optional(),
  filters: RankingsFiltersSchema.optional(),
  group_key: z.string(),
})

export const RankingsRetentionResponseSchema = z.object({
  group_key: z.string(),
  video_play_curve_actions: z.array(z.number()),
})

// ===== Global Search (Sidebar) =====

// Children (detalhe por ad_id)
// Reutilizado tanto para /rankings/ad-name/{ad_name}/children quanto para /rankings/ad-id/{ad_id}
export const RankingsChildrenItemSchema = z.object({
  account_id: z.string().nullable().optional(),
  // Packs de onde vieram as metricas da filha, restritos a selecao (migration 134).
  // ATENCAO: este schema nao tem .passthrough() — chave nao declarada aqui e
  // silenciosamente descartada, e o filtro por Pack da visao expandida some.
  pack_ids: z.array(z.string()).nullable().optional(),
  ad_id: z.string(),
  ad_name: z.string().nullable().optional(),
  status_resolved: z.boolean().optional(),
  effective_status: z.string().nullable().optional(), // Status do anúncio (ACTIVE, PAUSED, ARCHIVED, etc.)
  campaign_name: z.string().nullable().optional(),
  adset_name: z.string().nullable().optional(),
  impressions: z.number(),
  clicks: z.number(),
  inline_link_clicks: z.number(),
  spend: z.number(),
  lpv: z.number(),
  plays: z.number(),
  video_total_thruplays: z.number().optional(),
  hook: z.number(),
  hold_rate: z.number().optional(),
  video_watched_p50: z.number().optional(),
  video_watched_p75: z.number().optional(),
  scroll_stop: z.number().optional(),
  ctr: z.number(),
  connect_rate: z.number(),
  cpm: z.number(),
  website_ctr: z.number().optional(),
  reach: z.number().optional(),
  frequency: z.number().nullable().optional(),
  leadscore_values: z.array(z.number()).optional(), // Array agregado de leadscore_values para calcular MQLs/leadscore médio
  leadscore_histogram: z.record(z.string(), z.number()).optional(),
  custom_histograms: z.record(z.string(), z.record(z.string(), z.number())).optional(), // 140
  conversions: z.record(z.string(), z.number()),
  thumbnail: z.string().nullable().optional(),
  video_play_curve_actions: z.array(z.number()).nullable().optional(),
  series: z
    .lazy(() => RankingsSeriesSchema)
    .nullable()
    .optional(),
})

export type RankingsItem = z.infer<typeof RankingsItemSchema>
export type RankingsChildrenItem = z.infer<typeof RankingsChildrenItemSchema>

export const AdCreativeResponseSchema = z.object({
  creative: z.object({
    id: z.string().optional(),
    actor_id: z.string().optional(),
    video_id: z.string().optional(),
    object_type: z.string().optional(),
    status: z.string().optional(),
    thumbnail_url: z.string().optional(),
    effective_object_story_id: z.string().optional(),
    instagram_permalink_url: z.string().optional(),
    body: z.string().optional(),
    call_to_action_type: z.string().optional(),
    title: z.string().optional(),
  }).passthrough(),
  adcreatives_videos_ids: z.array(z.string()),
  creative_video_id: z.string().nullable().optional(),
  primary_video_id: z.string().nullable().optional(),
  media_type: z.enum(['video', 'image', 'unknown']).nullable().optional(),
  video_owner_page_id: z.string().nullable().optional(),
})

export type AdCreativeResponse = z.infer<typeof AdCreativeResponseSchema>

export type RankingsFilters = z.infer<typeof RankingsFiltersSchema>
export type RankingsRequest = z.infer<typeof RankingsRequestSchema>
export type RankingsResponse = z.infer<typeof RankingsResponseSchema>
export type RankingsSeriesRequest = z.infer<typeof RankingsSeriesRequestSchema>
export type RankingsSeriesResponse = z.infer<typeof RankingsSeriesResponseSchema>
export type RankingsRetentionRequest = z.infer<typeof RankingsRetentionRequestSchema>
export type RankingsRetentionResponse = z.infer<typeof RankingsRetentionResponseSchema>

// Aliases semânticos para futuras evoluções, mantendo compatibilidade com o nome antigo "Rankings"
export type AdPerformanceRequest = RankingsRequest;
export type AdPerformanceItem = RankingsItem;
export type AdPerformanceResponse = RankingsResponse;
export type AdDetailItem = RankingsChildrenItem;

// ========== Bulk Ads Upload ==========
export const AdsTreeAdSchema = z.object({
  ad_id: z.string(),
  ad_name: z.string().nullable().optional(),
  account_id: z.string().nullable().optional(),
  status: z.string().nullable().optional(),
  thumbnail_url: z.string().nullable().optional(),
})

export const AdsTreeAdsetSchema = z.object({
  adset_id: z.string(),
  adset_name: z.string().nullable().optional(),
  status: z.string().nullable().optional(),
  ads: z.array(AdsTreeAdSchema),
})

export const AdsTreeCampaignSchema = z.object({
  campaign_id: z.string(),
  campaign_name: z.string().nullable().optional(),
  status: z.string().nullable().optional(),
  adsets: z.array(AdsTreeAdsetSchema),
})

export const AdsTreeResponseSchema = z.array(AdsTreeCampaignSchema)

export const FlatAdSchema = z.object({
  ad_id: z.string(),
  ad_name: z.string().nullable().optional(),
  account_id: z.string().nullable().optional(),
  adset_id: z.string(),
  adset_name: z.string().nullable().optional(),
  campaign_id: z.string(),
  campaign_name: z.string().nullable().optional(),
  status: z.string().nullable().optional(),
  thumbnail_url: z.string().nullable().optional(),
})

export const AdsSearchResponseSchema = z.object({
  items: z.array(FlatAdSchema),
  next_offset: z.number().int().nullable(),
  has_more: z.boolean(),
})

export const AdCreativeDetailResponseSchema = z.object({
  creative: z.record(z.any()),
  body: z.string().nullable().optional(),
  title: z.string().nullable().optional(),
  call_to_action: z.string().nullable().optional(),
  link_url: z.string().nullable().optional(),
  thumbnail_url: z.string().nullable().optional(),
  video_url: z.string().nullable().optional(),
  format: z.string().nullable().optional(),
  family: z.string(),
  supports_bulk_clone: z.boolean(),
  supports_media_swap: z.boolean().optional().default(false),
  warnings: z.array(z.string()).default([]),
  media_slots: z.array(
    z.object({
      slot_key: z.string(),
      display_name: z.string(),
      media_type: z.enum(["image", "video"]),
      source: z.string(),
      label_name: z.string().nullable().optional(),
      rules_count: z.number().int(),
      placements_summary: z.array(z.string()).default([]),
      required: z.boolean().default(true),
      primary_placement: z.string().default(""),
      aspect_ratio: z.string().default(""),
      compatible_slot_keys: z.array(z.string()).default([]),
    }),
  ).default([]),
  is_multi_slot: z.boolean().default(false),
  slot_count: z.number().int().default(0),
})

export const BulkAdItemConfigSchema = z.object({
  file_index: z.number().int().min(0).optional(),
  bundle_id: z.string().optional(),
  bundle_name: z.string().nullable().optional(),
  slot_files: z.record(z.string(), z.number().int().min(0)).optional(),
  adset_id: z.string(),
  adset_name: z.string().nullable().optional(),
  ad_name: z.string(),
}).superRefine((value, ctx) => {
  const hasFileIndex = value.file_index !== undefined
  const hasSlotFiles = !!value.slot_files && Object.keys(value.slot_files).length > 0
  if (!hasFileIndex && !hasSlotFiles) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: "file_index ou slot_files e obrigatorio" })
  }
  if (hasFileIndex && hasSlotFiles) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: "file_index e slot_files sao mutuamente exclusivos" })
  }
  if (hasSlotFiles && !value.bundle_id) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: "bundle_id e obrigatorio quando slot_files e enviado" })
  }
})

export const BulkAdConfigSchema = z.object({
  template_ad_id: z.string(),
  account_id: z.string(),
  connection_id: z.string().uuid().nullable().optional(),
  status: z.enum(["ACTIVE", "PAUSED"]),
  bundle_strategy: z.enum(["legacy_single_file", "explicit_bundles"]).optional(),
  items: z.array(BulkAdItemConfigSchema).min(1).max(500),
})

export const BulkAdItemProgressSchema = z.object({
  id: z.string(),
  file_name: z.string(),
  file_index: z.number().int(),
  bundle_id: z.string().nullable().optional(),
  bundle_name: z.string().nullable().optional(),
  slot_files: z.record(z.string(), z.number().int()).nullable().optional(),
  is_multi_slot: z.boolean().nullable().optional(),
  adset_id: z.string().nullable().optional(),
  adset_name: z.string().nullable().optional(),
  ad_name: z.string(),
  status: z.string(),
  meta_ad_id: z.string().nullable().optional(),
  meta_creative_id: z.string().nullable().optional(),
  error_message: z.string().nullable().optional(),
  error_code: z.string().nullable().optional(),
  error_category: z.string().nullable().optional(),
  error_details: z.record(z.string(), z.unknown()).nullable().optional(),
})

export const BulkAdProgressResponseSchema = z.object({
  job_id: z.string(),
  status: z.string(),
  progress: z.number(),
  message: z.string(),
  items: z.array(BulkAdItemProgressSchema),
  summary: z.object({
    total: z.number(),
    success: z.number(),
    error: z.number(),
    pending: z.number(),
  }),
})

export type AdsTreeAd = z.infer<typeof AdsTreeAdSchema>
export type AdsTreeAdset = z.infer<typeof AdsTreeAdsetSchema>
export type AdsTreeCampaign = z.infer<typeof AdsTreeCampaignSchema>
export type AdsTreeResponse = z.infer<typeof AdsTreeResponseSchema>
export type FlatAd = z.infer<typeof FlatAdSchema>
export type AdsSearchResponse = z.infer<typeof AdsSearchResponseSchema>
export type AdCreativeDetailResponse = z.infer<typeof AdCreativeDetailResponseSchema>
export type BulkAdItemConfig = z.infer<typeof BulkAdItemConfigSchema>
export type BulkAdConfig = z.infer<typeof BulkAdConfigSchema>
export type BulkAdItemProgress = z.infer<typeof BulkAdItemProgressSchema>
export type BulkAdProgressResponse = z.infer<typeof BulkAdProgressResponseSchema>

// ========== Campaign Bulk (Duplicar Campanha) ==========

export const CampaignAdsetConfigSchema = z.object({
  id: z.string(),
  name: z.string(),
  status: z.string().nullable().optional(),
  targeting: z.record(z.any()).nullable().optional(),
  optimization_goal: z.string().nullable().optional(),
  billing_event: z.string().nullable().optional(),
  bid_amount: z.number().nullable().optional(),
  daily_budget: z.number().nullable().optional(),
  lifetime_budget: z.number().nullable().optional(),
  promoted_object: z.record(z.any()).nullable().optional(),
  attribution_spec: z.array(z.any()).nullable().optional(),
  destination_type: z.string().nullable().optional(),
  pacing_type: z.array(z.string()).nullable().optional(),
  has_ads_transparency: z.boolean().default(false),
})

export const CampaignTemplateResponseSchema = z.object({
  campaign_id: z.string(),
  campaign_name: z.string(),
  campaign_objective: z.string().nullable().optional(),
  campaign_bid_strategy: z.string().nullable().optional(),
  campaign_daily_budget: z.number().nullable().optional(),
  campaign_lifetime_budget: z.number().nullable().optional(),
  campaign_budget_optimization: z.boolean().nullable().optional(),
  adsets: z.array(CampaignAdsetConfigSchema),
  ad_id: z.string(),
  ad_name: z.string(),
  account_id: z.string().nullable().optional(),
  account_requires_ads_transparency: z.boolean().default(false),
  user_can_publish: z.boolean().default(true),
  missing_page_id: z.string().nullable().optional(),
  missing_page_name: z.string().nullable().optional(),
})

export const CampaignBulkItemConfigSchema = z.object({
  ad_name: z.string().min(1),
  campaign_name: z.string().optional(),        // override por item: nome final renderizado
  adset_name_template: z.string().optional(),  // override por item: template parcial do conjunto
  slot_media: z.record(z.string(), z.number().int().min(0)),
}).refine(
  (v) => Object.keys(v.slot_media).length > 0,
  { message: "slot_media deve conter ao menos um slot" }
)

export const CampaignBulkConfigSchema = z.object({
  template_ad_id: z.string(),
  account_id: z.string(),
  connection_id: z.string().uuid().nullable().optional(),
  status: z.enum(["ACTIVE", "PAUSED"]),
  adset_ids: z.array(z.string()).min(1),
  campaign_name_template: z.string(),
  adset_name_template: z.string(),
  campaign_budget_override: z.number().int().optional(),
  items: z.array(CampaignBulkItemConfigSchema).min(1).max(100),
})

export const ErrorCategorySchema = z.enum(["retryable", "template_replaceable", "auth", "fatal"])
export type ErrorCategory = z.infer<typeof ErrorCategorySchema>

export const CampaignBulkItemProgressSchema = z.object({
  id: z.string(),
  ad_name: z.string(),
  slot_media: z.record(z.string(), z.number()).nullable().optional(),
  campaign_name_template: z.string().nullable().optional(),
  adset_name_template: z.string().nullable().optional(),
  status: z.string(),
  meta_creative_id: z.string().nullable().optional(),
  error_message: z.string().nullable().optional(),
  error_code: z.string().nullable().optional(),
  error_category: ErrorCategorySchema.nullable().optional(),
  error_details: z.record(z.string(), z.unknown()).nullable().optional(),
})

export const CampaignBulkProgressResponseSchema = z.object({
  job_id: z.string(),
  status: z.string(),
  progress: z.number(),
  message: z.string(),
  items: z.array(CampaignBulkItemProgressSchema),
  summary: z.object({
    total: z.number(),
    success: z.number(),
    error: z.number(),
    pending: z.number(),
  }),
})

export type CampaignAdsetConfig = z.infer<typeof CampaignAdsetConfigSchema>
export type CampaignTemplateResponse = z.infer<typeof CampaignTemplateResponseSchema>
export type CampaignBulkItemConfig = z.infer<typeof CampaignBulkItemConfigSchema>
export type CampaignBulkConfig = z.infer<typeof CampaignBulkConfigSchema>
export type CampaignBulkItemProgress = z.infer<typeof CampaignBulkItemProgressSchema>
export type CampaignBulkProgressResponse = z.infer<typeof CampaignBulkProgressResponseSchema>

// ========== Transcription ==========
export interface TimestampedWord {
  start: number
  end: number
  text: string
  confidence: number
}

export interface AdTranscriptionResponse {
  id: string
  ad_name: string
  status: "processing" | "completed" | "failed"
  full_text: string | null
  timestamped_text: TimestampedWord[] | null
  metadata: any | null
  created_at?: string
  updated_at?: string
}

export interface TranscriptionAdInfo {
  ad_name: string
  thumbnail_url?: string | null
}

export interface PackTranscriptionStatus {
  total_ads: number
  total_video_ads: number
  transcribed: number
  untranscribed: number
  no_voice: number
  processing: number
  untranscribed_ads: TranscriptionAdInfo[]
  processing_ads: TranscriptionAdInfo[]
  transcribed_ads: TranscriptionAdInfo[]
  no_voice_ads: TranscriptionAdInfo[]
}

// ========== Meta API Usage ==========
export interface MetaUsageAppUsage {
  call_count?: number
  total_cputime?: number
  total_time?: number
}

export interface MetaUsageBucEntry {
  type?: string
  call_count?: number
  total_cputime?: number
  total_time?: number
  estimated_time_to_regain_access?: number
}

export interface MetaUsageLatest {
  created_at: string
  call_count_pct: number | null
  cputime_pct: number | null
  total_time_pct: number | null
  regain_access_minutes: number | null
  business_use_case_usage: Record<string, MetaUsageBucEntry[]> | null
  ad_account_usage: Record<string, any> | null
}

export interface MetaUsageTopRoute {
  route: string
  calls: number
  cputime_sum: number
}

export interface MetaUsageSummaryResponse {
  latest: MetaUsageLatest | null
  calls_24h: number
  calls_7d: number
  top_routes_24h: MetaUsageTopRoute[]
}

export interface MetaUsageCall {
  id: string
  created_at: string
  user_id: string | null
  route: string | null
  page_route: string | null
  service_name: string | null
  ad_account_id: string | null
  meta_endpoint: string | null
  http_method: string | null
  http_status: number | null
  response_ms: number | null
  call_count_pct: number | null
  cputime_pct: number | null
  total_time_pct: number | null
  regain_access_minutes: number | null
  business_use_case_usage: Record<string, MetaUsageBucEntry[]> | null
  ad_account_usage: Record<string, any> | null
}

export interface MetaUsageCallsParams {
  route?: string
  service_name?: string
  ad_account_id?: string
  from?: string
  to?: string
  min_cputime?: number
  page?: number
  page_size?: number
}

export interface MetaUsageCallsResponse {
  items: MetaUsageCall[]
  total: number | null
  page: number
  page_size: number
}

export interface MetaUsageDistinctResponse {
  routes: string[]
  services: string[]
  ad_accounts: string[]
}

// ── Histórico de ações do pack (P3.5) ───────────────────────────────────────
// `action` é vocabulário fechado no backend (app/services/pack_action_log.py).
// A união literal aqui é o que garante que a tradução para português na UI
// cubra todos os casos — um verbo novo no backend quebra o build, em vez de
// aparecer cru na tela.
export type PackActionVerb =
  | 'ad.status'
  | 'adset.status'
  | 'campaign.status'
  | 'adset.budget'
  | 'campaign.budget'
  | 'pack.refresh'
  | 'pack.transcribe'
  | 'pack.sheet_sync'
  | 'pack.sheet_relink'
  | 'pack.sheet_columns'
  | 'job.cancel'
  | 'pack.judgment'
  | 'pack.auto_refresh'
  | 'pack.rename'
  | 'pack.date_range'
  | 'pack.delete'
  | 'share.grant'
  | 'share.role'
  | 'share.revoke'
  | 'share.leave'

export interface PackActivityEntry {
  id: string
  created_at: string
  actor_id: string
  actor_name: string | null
  actor_role: 'dono' | 'editor' | 'viewer'
  action: PackActionVerb
  target_type: string | null
  target_ids: string[]
  target_count: number
  detail: Record<string, unknown> | null
  status: 'ok' | 'error' | 'partial'
  error: string | null
  pack_name: string | null
}

export interface PackActivityResponse {
  pack_id: string
  entries: PackActivityEntry[]
  /** Cursor para a página seguinte; null quando acabou. */
  next_before: string | null
}

// ---------------------------------------------------------------------------
// Chat Analista (backend/app/routes/chat.py) — job + polling
// ---------------------------------------------------------------------------
export const ChatMessageStatusSchema = z.enum(['pending', 'complete', 'partial', 'failed', 'cancelled'])
export type ChatMessageStatus = z.infer<typeof ChatMessageStatusSchema>

export const ChatProgressEntrySchema = z.object({
  step: z.number(),
  tool: z.string(),
  purpose: z.string(),
  ms: z.number(),
  rows: z.number().optional(),
  error: z.string().optional(),
})

export const ChatToolCallSchema = z.object({
  tool: z.string(),
  input: z.record(z.string(), z.unknown()),
  duration_ms: z.number(),
  rows: z.number().nullable().optional(),
  output_summary: z.string().optional(),
  error: z.string().optional(),
})

export const ChatMessageSchema = z.object({
  id: z.string(),
  conversation_id: z.string().nullable().optional(),
  role: z.enum(['user', 'assistant', 'system']),
  content: z.string().nullable(),
  status: ChatMessageStatusSchema,
  failure_reason: z.string().nullable().optional(),
  progress: z.array(ChatProgressEntrySchema),
  tool_calls: z.array(ChatToolCallSchema),
  usage: z.record(z.string(), z.unknown()).nullable().optional(),
  action_type: z.string().nullable().optional(),
  created_at: z.string().nullable().optional(),
  completed_at: z.string().nullable().optional(),
  // 👍 (1) / 👎 (-1) e comentário de quem perguntou (migration 177). Só em resposta.
  feedback_rating: z.union([z.literal(1), z.literal(-1)]).nullable().optional(),
  feedback_text: z.string().nullable().optional(),
})
export type ChatMessage = z.infer<typeof ChatMessageSchema>

export const ChatConversationSchema = z.object({
  id: z.string(),
  title: z.string().nullable(),
  pack_ids: z.array(z.string()),
  action_type: z.string().nullable(),
  focus_date_start: z.string(),
  focus_date_stop: z.string(),
  status: z.enum(['active', 'pack_unavailable']),
  cancel_requested_at: z.string().nullable().optional(),
  created_at: z.string().nullable().optional(),
  updated_at: z.string().nullable().optional(),
})
export type ChatConversation = z.infer<typeof ChatConversationSchema>

export const ChatQuotaSchema = z.object({
  used: z.number(),
  quota: z.number(),
  resets_at: z.string(),
})
export type ChatQuota = z.infer<typeof ChatQuotaSchema>

export const ChatStatusResponseSchema = z.object({
  enabled: z.boolean(),
  quota: ChatQuotaSchema.nullable(),
  busy: z
    .object({
      message_id: z.string().nullable(),
      conversation_id: z.string().nullable(),
      busy_until: z.string().nullable(),
    })
    .nullable(),
  /** Teto de packs por conversa (MAX_PACKS_PER_CONVERSATION no backend). Fallback 5
   * cobre uma resposta antiga em cache do TanStack Query, de antes deste campo existir. */
  max_packs: z.number().optional().default(10),
  /** Modelos do seletor (CHAT_MODELS no backend), na ordem; o primeiro nunca e garantido
   * como padrao — o padrao e `default_model`. */
  models: z.array(z.object({ id: z.string(), label: z.string() })).optional().default([]),
  default_model: z.string().nullable().optional(),
})
export type ChatStatusResponse = z.infer<typeof ChatStatusResponseSchema>

export const ChatCreateConversationResponseSchema = z.object({
  conversation: ChatConversationSchema,
  packs: z.array(z.object({ pack_id: z.string(), name: z.string(), role: z.string() })),
})
export type ChatCreateConversationResponse = z.infer<typeof ChatCreateConversationResponseSchema>

export const ChatSendMessageResponseSchema = z.object({
  conversation_id: z.string(),
  user_message: ChatMessageSchema,
  assistant_message: ChatMessageSchema,
  quota: ChatQuotaSchema,
})
export type ChatSendMessageResponse = z.infer<typeof ChatSendMessageResponseSchema>

export const ChatMessagesResponseSchema = z.object({
  conversation: ChatConversationSchema,
  messages: z.array(ChatMessageSchema),
})
export type ChatMessagesResponse = z.infer<typeof ChatMessagesResponseSchema>

/** Corpo de erro das rotas do chat: `detail` e um objeto com `code`. */
export const ChatErrorDetailSchema = z.object({
  code: z.enum([
    'chat_disabled',
    'chat_quota',
    'chat_busy',
    'chat_unavailable',
    'chat_pack_conflict',
    'chat_pack_unavailable',
    'chat_conversation_not_found',
    'chat_message_not_found',
    'chat_bad_period',
    'chat_no_packs',
    'chat_too_many_packs',
    'chat_bad_model',
  ]),
  detail: z.string(),
  message_id: z.string().nullable().optional(),
  conversation_id: z.string().nullable().optional(),
  busy_until: z.string().nullable().optional(),
  used: z.number().optional(),
  quota: z.number().optional(),
  resets_at: z.string().optional(),
  missing_pack_ids: z.array(z.string()).optional(),
  pairs: z.array(z.array(z.string())).optional(),
  max_packs: z.number().optional(),
  models: z.array(z.string()).optional(),
})
export type ChatErrorDetail = z.infer<typeof ChatErrorDetailSchema>
