-- Volta atrás da 209. Só depois de voltar o backend: o backend da 209 chama esta função.
-- `present_parent_ids` (151) nunca saiu, então o backend antigo segue funcionando.
-- Sem `-1`: CONCURRENTLY não roda em transação. O índice da 206 volta antes de o novo sair.
CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_campaign_user_ad_idx
  ON public.ads USING btree (campaign_id) INCLUDE (user_id, ad_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_user_campaign_ad_idx;

BEGIN;

DROP FUNCTION IF EXISTS public.parent_entities_in_scope(uuid, text[], text[]);

COMMIT;
