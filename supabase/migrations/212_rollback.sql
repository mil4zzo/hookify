-- Rollback da 212. Antes, volte o backend para o upsert direto em ad_metrics
-- (sb.table("ad_metrics").upsert(..., on_conflict="user_id,pack_id,ad_id,date")):
-- o backend da 212 chama esta função e quebra o refresh sem ela.
DROP FUNCTION IF EXISTS public.upsert_ad_metrics_changed(jsonb);
