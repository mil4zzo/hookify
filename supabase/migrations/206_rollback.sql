-- Volta atrás da 206: os índices voltam a ser os de antes (sem o ad_id). Sem BEGIN
-- (CONCURRENTLY). O de campanha do inventário volta ao da 205.
CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_user_ad_name_media_idx
  ON public.ads USING btree (user_id, ad_name) INCLUDE (media_type);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_user_ad_name_media_id_idx;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_user_adset_campaign_idx
  ON public.ads USING btree (user_id, adset_id) INCLUDE (campaign_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_user_adset_campaign_id_idx;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_campaign_idx
  ON public.ads USING btree (campaign_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_campaign_user_ad_idx;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ad_pack_inventory_user_ad_name_idx
  ON public.ad_pack_inventory USING btree (user_id, ad_name);
DROP INDEX CONCURRENTLY IF EXISTS public.ad_pack_inventory_user_ad_name_id_idx;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ad_pack_inventory_user_adset_idx
  ON public.ad_pack_inventory USING btree (user_id, adset_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ad_pack_inventory_user_adset_id_idx;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ad_pack_inventory_user_campaign_idx
  ON public.ad_pack_inventory USING btree (user_id, campaign_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ad_pack_inventory_user_campaign_id_idx;
