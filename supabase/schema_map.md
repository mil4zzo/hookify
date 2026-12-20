# Schema Map — Hookify

Mapa compacto do schema do banco. **Fonte da verdade: `schema.sql`** (gerado via pg_dump).  
Este arquivo é gerado automaticamente por `supabase/generate_schema_map.py` — não edite manualmente.

**Quando usar este arquivo:** para saber quais colunas e tipos existem em cada tabela.  
**Quando usar `schema.sql`:** para detalhes de constraints, índices, RLS policies, funções/RPCs, triggers.

---

## Tabelas

### ad_accounts
Contas de anúncios do Meta vinculadas a um usuário.

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | text | NOT NULL |
| user_id | uuid | NOT NULL |
| name | text |  |
| account_status | integer |  |
| user_tasks | text[] |  |
| business_id | text |  |
| business_name | text |  |
| instagram_accounts | jsonb |  |
| created_at | timestamp | DEFAULT |
| updated_at | timestamp | DEFAULT |
| connection_id | uuid |  |
| requires_ads_transparency | boolean | NOT NULL, DEFAULT |
| currency | text |  |

---

### ad_media_library

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| account_id | text | NOT NULL |
| source | text | NOT NULL |
| fingerprint | text | NOT NULL |
| file_name | text | NOT NULL |
| media_type | text | NOT NULL |
| size_bytes | bigint |  |
| width | integer |  |
| height | integer |  |
| duration_ms | integer |  |
| status | text | NOT NULL, DEFAULT |
| bytes_sent | bigint | NOT NULL, DEFAULT |
| image_hash | text |  |
| video_id | text |  |
| thumbnail_hash | text |  |
| upload_session | jsonb |  |
| drive_file_id | text |  |
| error_message | text |  |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### ad_pack_inventory

| Coluna | Tipo | Flags |
|--------|------|-------|
| user_id | uuid | NOT NULL |
| pack_id | uuid | NOT NULL |
| ad_id | text | NOT NULL |
| account_id | text |  |
| campaign_id | text |  |
| campaign_name | text |  |
| adset_id | text |  |
| adset_name | text |  |
| ad_name | text |  |
| first_active_date | date | NOT NULL |
| last_active_date | date | NOT NULL |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### ad_shares

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| token | text | NOT NULL |
| date_start | date | NOT NULL |
| date_stop | date | NOT NULL |
| currency | text |  |
| items | jsonb | NOT NULL, DEFAULT |
| view_count | integer | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| expires_at | timestamp |  |
| revoked_at | timestamp |  |
| averages | jsonb |  |
| highlight_metrics | jsonb | NOT NULL, DEFAULT |

---

### ad_sheet_integrations
Integrações com Google Sheets para importar leadscores via planilha.

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| owner_id | uuid | NOT NULL |
| spreadsheet_id | text | NOT NULL |
| worksheet_title | text | NOT NULL |
| match_strategy | text | NOT NULL, DEFAULT |
| ad_id_column | text | NOT NULL |
| date_column | text | NOT NULL |
| leadscore_column | text |  |
| last_synced_at | timestamp |  |
| last_sync_status | text |  |
| created_at | timestamp | DEFAULT |
| updated_at | timestamp | DEFAULT |
| date_format | text |  |
| pack_id | uuid |  |
| connection_id | uuid |  |
| last_successful_sync_at | timestamp |  |
| ad_id_column_index | integer |  |
| date_column_index | integer |  |
| leadscore_column_index | integer |  |
| spreadsheet_name | text |  |
| spreadsheet_renamed_from | text |  |

---

### ad_tags

| Coluna | Tipo | Flags |
|--------|------|-------|
| user_id | uuid | NOT NULL |
| tag_id | uuid | NOT NULL |
| ad_name | text | NOT NULL |
| created_at | timestamp | NOT NULL, DEFAULT |
| created_by | uuid |  |
| pack_id | uuid | NOT NULL |

---

### ad_transcriptions
Transcrições de áudio/vídeo dos criativos de anúncios via AssemblyAI.

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| ad_name | text | NOT NULL |
| status | text | NOT NULL, DEFAULT |
| full_text | text |  |
| timestamped_text | jsonb |  |
| metadata | jsonb |  |
| created_at | timestamp | DEFAULT |
| updated_at | timestamp | DEFAULT |
| ad_ids | text[] | DEFAULT |

---

### board_groups

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| board_id | uuid | NOT NULL |
| user_id | uuid | NOT NULL |
| name | text | NOT NULL |
| color | text | NOT NULL, DEFAULT |
| "position" | integer | NOT NULL, DEFAULT |
| rules | jsonb | NOT NULL, DEFAULT |
| sort_metric | text | NOT NULL, DEFAULT |
| sort_direction | text | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### boards

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| name | text | NOT NULL |
| "position" | integer | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### campaign_launch_items

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| job_id | text | NOT NULL |
| user_id | uuid | NOT NULL |
| "position" | integer | NOT NULL |
| ad_name | text | NOT NULL |
| campaign_name | text | NOT NULL |
| adset_name_template | text | NOT NULL |
| media | jsonb | NOT NULL |
| status | text | NOT NULL, DEFAULT |
| step | text |  |
| meta_campaign_id | text |  |
| meta_creative_id | text |  |
| adsets | jsonb | NOT NULL, DEFAULT |
| error_message | text |  |
| error_code | text |  |
| error_details | jsonb |  |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### chat_conversations

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| title | text |  |
| pack_ids | uuid[] | NOT NULL |
| action_type | text |  |
| focus_date_start | date | NOT NULL |
| focus_date_stop | date | NOT NULL |
| status | text | NOT NULL, DEFAULT |
| cancel_requested_at | timestamp |  |
| archived_at | timestamp |  |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### chat_messages

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| conversation_id | uuid | NOT NULL |
| user_id | uuid | NOT NULL |
| role | text | NOT NULL |
| content | text |  |
| status | text | NOT NULL, DEFAULT |
| failure_reason | text |  |
| progress | jsonb | NOT NULL, DEFAULT |
| tool_calls | jsonb | NOT NULL, DEFAULT |
| usage | jsonb |  |
| action_type | text |  |
| created_at | timestamp | NOT NULL, DEFAULT |
| completed_at | timestamp |  |
| feedback_rating | smallint |  |
| feedback_text | text |  |
| feedback_at | timestamp |  |

---

### chat_user_leases

| Coluna | Tipo | Flags |
|--------|------|-------|
| user_id | uuid | NOT NULL |
| busy_until | timestamp | NOT NULL |
| message_id | uuid |  |

---

### conversion_keys

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | integer | NOT NULL |
| key | text | NOT NULL |

---

### facebook_connections
Conexões OAuth do Facebook vinculadas a usuários.

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| facebook_user_id | text | NOT NULL |
| facebook_name | text |  |
| facebook_email | text |  |
| access_token | text | NOT NULL |
| refresh_token | text |  |
| expires_at | timestamp |  |
| scopes | text[] |  |
| is_primary | boolean | DEFAULT |
| created_at | timestamp | DEFAULT |
| updated_at | timestamp | DEFAULT |
| facebook_picture_url | text |  |
| status | text | DEFAULT |
| picture_storage_path | text |  |
| picture_cached_at | timestamp |  |
| picture_source_url | text |  |

---

### folder_shares

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| folder_id | uuid | NOT NULL |
| owner_id | uuid | NOT NULL |
| grantee_id | uuid | NOT NULL |
| role | text | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### folders

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| name | text | NOT NULL |
| parent_id | uuid |  |
| "position" | integer | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |
| judgment | jsonb |  |
| judgment_preset_id | uuid |  |

---

### google_accounts
Contas Google OAuth vinculadas a usuários (para acesso ao Sheets).

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| access_token | text | NOT NULL |
| refresh_token | text |  |
| expires_at | timestamp |  |
| scopes | text[] |  |
| created_at | timestamp | DEFAULT |
| updated_at | timestamp | DEFAULT |
| google_user_id | text |  |
| google_email | text |  |
| google_name | text |  |
| is_primary | boolean | DEFAULT |

---

### jobs
Jobs assíncronos de longa duração (ex: criação em lote de anúncios).

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | text | NOT NULL |
| user_id | uuid | NOT NULL |
| status | text | NOT NULL |
| progress | integer | DEFAULT |
| message | text |  |
| payload | jsonb |  |
| result_count | integer |  |
| created_at | timestamp | DEFAULT |
| updated_at | timestamp | DEFAULT |
| processing_owner | text |  |
| processing_claimed_at | timestamp |  |
| processing_lease_until | timestamp |  |
| processing_attempts | integer | NOT NULL, DEFAULT |

**Status válidos:** `pending`, `running`, `processing`, `persisting`, `meta_running`, `meta_completed`, `completed`, `failed`, `error`, `cancelled`

---

### judgment_presets

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL, DEFAULT |
| name | text | NOT NULL |
| judgment | jsonb | NOT NULL |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### mcp_calls

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | bigint | NOT NULL |
| user_id | uuid | NOT NULL |
| token_id | uuid |  |
| tool | text | NOT NULL |
| ok | boolean | NOT NULL |
| duration_ms | integer |  |
| created_at | timestamp | NOT NULL, DEFAULT |
| packs | smallint |  |
| error | text |  |
| input | text |  |
| counts_quota | boolean | NOT NULL, DEFAULT |

---

### mcp_tokens

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| name | text | NOT NULL |
| token_hash | text | NOT NULL |
| prefix | text | NOT NULL |
| created_at | timestamp | NOT NULL, DEFAULT |
| last_used_at | timestamp |  |
| revoked_at | timestamp |  |

---

### meta_api_usage

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| user_id | uuid |  |
| route | text |  |
| service_name | text |  |
| ad_account_id | text |  |
| meta_endpoint | text |  |
| http_method | text |  |
| http_status | integer |  |
| response_ms | integer |  |
| call_count_pct | numeric |  |
| cputime_pct | numeric |  |
| total_time_pct | numeric |  |
| business_use_case_usage | jsonb |  |
| ad_account_usage | jsonb |  |
| page_route | text |  |
| regain_access_minutes | integer |  |

---

### pack_action_log

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| pack_ids | uuid[] | NOT NULL |
| pack_name | text |  |
| owner_id | uuid | NOT NULL |
| actor_id | uuid | NOT NULL |
| actor_role | text | NOT NULL |
| action | text | NOT NULL |
| target_type | text |  |
| target_ids | text[] | NOT NULL, DEFAULT |
| target_count | integer | NOT NULL, DEFAULT |
| detail | jsonb |  |
| status | text | NOT NULL, DEFAULT |
| error | text |  |
| route | text |  |

---

### pack_folder_members

| Coluna | Tipo | Flags |
|--------|------|-------|
| user_id | uuid | NOT NULL |
| pack_id | uuid | NOT NULL |
| folder_id | uuid | NOT NULL |
| created_at | timestamp | NOT NULL, DEFAULT |
| contributed | boolean | NOT NULL, DEFAULT |

---

### pack_shares

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| pack_id | uuid | NOT NULL |
| owner_id | uuid | NOT NULL |
| grantee_id | uuid | NOT NULL |
| role | text | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |
| source_folder_id | uuid |  |

---

### packs
Agrupamentos de anúncios definidos pelo usuário para análise comparativa.

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| adaccount_id | text |  |
| name | text | NOT NULL |
| date_start | date | NOT NULL |
| date_stop | date | NOT NULL |
| level | text | NOT NULL |
| filters | jsonb | NOT NULL, DEFAULT |
| stats | jsonb |  |
| created_at | timestamp | DEFAULT |
| updated_at | timestamp | DEFAULT |
| auto_refresh | boolean | NOT NULL, DEFAULT |
| last_refreshed_at | date |  |
| refresh_status | text | DEFAULT |
| last_prompted_at | date |  |
| refresh_lock_until | timestamp |  |
| ad_ids | text[] | DEFAULT |
| sheet_integration_id | uuid |  |
| conversion_types | text[] | NOT NULL, DEFAULT |
| mql_leadscore_min | numeric |  |
| target_cpr | jsonb |  |
| diagnostic_cost_metric | text |  |
| last_status_sync_at | timestamp |  |
| refresh_actor_id | uuid |  |
| attribution_window_days | integer |  |
| attribution_setting | text |  |
| lead_economics | jsonb |  |
| judgment_preset_id | uuid |  |

---

### parent_entities

| Coluna | Tipo | Flags |
|--------|------|-------|
| user_id | uuid | NOT NULL |
| entity_id | text | NOT NULL |
| level | text | NOT NULL |
| account_id | text |  |
| campaign_id | text |  |
| daily_budget | bigint |  |
| lifetime_budget | bigint |  |
| budget_mode | text |  |
| effective_status | text |  |
| updated_at | timestamp | NOT NULL, DEFAULT |
| ads_count | integer |  |
| end_time | timestamp |  |

---

### sheet_column_mappings

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| integration_id | uuid | NOT NULL |
| owner_id | uuid | NOT NULL |
| column_index | integer | NOT NULL |
| column_name | text | NOT NULL, DEFAULT |
| label | text | NOT NULL |
| kind | text | NOT NULL |
| config | jsonb | NOT NULL, DEFAULT |
| "position" | integer | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### stripe_events

| Coluna | Tipo | Flags |
|--------|------|-------|
| event_id | text | NOT NULL |
| type | text | NOT NULL |
| received_at | timestamp | NOT NULL, DEFAULT |
| status | text | NOT NULL, DEFAULT |
| processed_at | timestamp |  |

---

### subscriptions

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| tier | text | NOT NULL, DEFAULT |
| source | text | DEFAULT |
| plan_id | text |  |
| granted_by | uuid |  |
| starts_at | timestamp | NOT NULL, DEFAULT |
| expires_at | timestamp |  |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |
| stripe_customer_id | text |  |
| stripe_subscription_id | text |  |
| stripe_status | text |  |
| cancel_at_period_end | boolean | NOT NULL, DEFAULT |

---

### tags

| Coluna | Tipo | Flags |
|--------|------|-------|
| id | uuid | NOT NULL, DEFAULT |
| user_id | uuid | NOT NULL |
| name | text | NOT NULL |
| slug | text |  |
| color | text | NOT NULL, DEFAULT |
| created_at | timestamp | NOT NULL, DEFAULT |
| updated_at | timestamp | NOT NULL, DEFAULT |

---

### user_preferences
Preferências e configurações personalizadas por usuário.

| Coluna | Tipo | Flags |
|--------|------|-------|
| user_id | uuid | NOT NULL |
| locale | text |  |
| timezone | text |  |
| currency | text |  |
| theme | text |  |
| default_adaccount_id | text | DEFAULT |
| created_at | timestamp | DEFAULT |
| updated_at | timestamp | DEFAULT |
| validation_criteria | jsonb | DEFAULT |
| mql_leadscore_min | numeric | DEFAULT |
| has_completed_onboarding | boolean | DEFAULT |
| niche | text |  |
| target_cpr | jsonb | DEFAULT |
| diagnostic_cost_metric | text | DEFAULT |

---

*Gerado em: 2026-12-20 — via `supabase/generate_schema_map.py`*
