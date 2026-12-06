-- 206: os anúncios de uma linha do Manager saem SÓ do índice (sem ler as linhas de `ads`).
--
-- ACHADO (produção, 06/12, logo depois da 205)
-- A atualização cirúrgica da 205 com 6 anúncios tocados na aba "Por anúncio" levou 3,0 s
-- frio (0,25 s quente), e 2,6 s disso foram 3.960 páginas lidas do disco. As 6 linhas
-- somam 2.580 anúncios; achar quem são custava 4.345 páginas: 1.950 em `ads` e 2.395 no
-- inventário. O índice por nome achava cada anúncio, mas o `ad_id` não estava nele —
-- então cada um era uma ida à linha da tabela (em `ads`, ~2 KB por linha = uma página
-- por anúncio, espalhadas).
--
-- O QUE MUDA
-- Os índices pelos quais a 205 acha os membros (nome, conjunto, campanha — em `ads` e no
-- inventário) passam a carregar o `ad_id` (INCLUDE): a busca vira Index Only Scan.
-- Substituição, não adição: mesma chave, então atendem tudo que os antigos atendiam.
--
-- CUSTO DE ESCRITA: nenhum na prática. `ad_id` e `user_id` nunca mudam numa linha, então
-- não tiram o HOT de UPDATE nenhum (o que tira é coluna que MUDA; ver a 124). Só o
-- tamanho: ~20 bytes por linha por índice.
--
-- CONCURRENTLY: não roda dentro de transação — sem BEGIN; via psql direto. Cada índice
-- novo nasce antes de o antigo sair, então nenhuma consulta fica sem índice no meio.
-- Volta atrás: 206_rollback.sql.

-- `ads` por nome (aba "Por anúncio"; também o mt_by_name da v201/v205, que segue servido)
CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_user_ad_name_media_id_idx
  ON public.ads USING btree (user_id, ad_name) INCLUDE (media_type, ad_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_user_ad_name_media_idx;

-- `ads` por conjunto
CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_user_adset_campaign_id_idx
  ON public.ads USING btree (user_id, adset_id) INCLUDE (campaign_id, ad_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_user_adset_campaign_idx;

-- `ads` por campanha (o filtro por usuário sai do próprio índice)
CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_campaign_user_ad_idx
  ON public.ads USING btree (campaign_id) INCLUDE (user_id, ad_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_campaign_idx;

-- inventário por nome, conjunto e campanha (o de campanha nasceu na 205 sem o ad_id)
CREATE INDEX CONCURRENTLY IF NOT EXISTS ad_pack_inventory_user_ad_name_id_idx
  ON public.ad_pack_inventory USING btree (user_id, ad_name) INCLUDE (ad_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ad_pack_inventory_user_ad_name_idx;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ad_pack_inventory_user_adset_id_idx
  ON public.ad_pack_inventory USING btree (user_id, adset_id) INCLUDE (ad_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ad_pack_inventory_user_adset_idx;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ad_pack_inventory_user_campaign_id_idx
  ON public.ad_pack_inventory USING btree (user_id, campaign_id) INCLUDE (ad_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ad_pack_inventory_user_campaign_idx;
