-- Volta atrás da 210. Só depois de voltar o backend: o backend da 210 chama esta função.
-- Sem `-1`: CONCURRENTLY não roda em transação.
CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_thumb_cached_at_idx
  ON public.ads USING btree (thumb_cached_at) WHERE (thumb_cached_at IS NOT NULL);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_user_name_key_ad_idx;

BEGIN;

DROP FUNCTION IF EXISTS public.cached_thumbs_by_ad_names(uuid, text[]);

COMMIT;
