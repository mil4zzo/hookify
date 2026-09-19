-- Rollback da 168. O caminho normal de volta atrás é o env
-- `ANALYTICS_MANAGER_COLUMNS_RPC=fetch_manager_rankings_v162` (sem deploy, sem SQL);
-- este arquivo é para desfazer a migration inteira.
BEGIN;
DROP FUNCTION IF EXISTS public.fetch_manager_rankings_v168(uuid, date, date, text, uuid[], text[], text, text, text, text, boolean, boolean, integer, integer, text, text, boolean, text);
CREATE INDEX IF NOT EXISTS ads_user_ad_status_idx
  ON public.ads (user_id, ad_id)
  INCLUDE (effective_status, meta_created_time, thumb_storage_path);
DROP INDEX IF EXISTS public.ads_user_ad_status_mt_idx;
COMMIT;
