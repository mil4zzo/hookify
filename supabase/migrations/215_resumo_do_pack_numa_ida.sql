-- 215: resumo do pack (cartão de /packs) e lista de anúncios do pack, cada um numa ida.
--
-- ACHADO (auditoria de 08/12): o fim de todo refresh calcula o resumo do cartão (gasto,
-- anúncios, nomes, campanhas, conjuntos) por um desvio que sobrou de antes da 145:
--   1. lê do mapa uma linha por anúncio-dia (`ad_metric_pack_map`, paginado de 1.000 em 1.000);
--   2. remonta o id composto `{dia}-{ad_id}` de cada linha;
--   3. busca essas linhas em `ad_metrics` em lotes de 200 ids na URL.
-- No maior pack (17,4 mil anúncios-dia) são ~106 idas ao banco com o usuário esperando o
-- refresh terminar. Desde a 145 `ad_metrics` tem o pack na chave: o recorte é direto.
-- A lista de anúncios do pack (`get_ads_for_pack`) também lia o mapa inteiro (uma linha
-- por anúncio-dia) só para tirar os ad_ids distintos.
--
-- PROVA (produção, 08/12, só leitura): resumo pelo caminho antigo (mapa → id composto →
-- ad_metrics do pack, mais inventário) × direto em ad_metrics do pack (mais inventário):
-- 72 de 72 packs idênticos nos 5 números; 0 linhas com id fora do formato `{dia}-{ad_id}`.
-- Maior pack, plano real: 133 ms, 11,7 mil páginas (2,6 mil do disco), 1 chamada.
-- O direto é mais correto que o mapa: falha ao gravar o mapa é engolida no refresh
-- (upsert_ad_metrics só registra), e aí a linha de ad_metrics sumiria do resumo.
--
-- SECURITY INVOKER e EXECUTE para authenticated: o fallback de pack legado em
-- /analytics/packs chama com o JWT do dono. A RLS é `user_id = auth.uid()` — igualdade
-- simples, o índice continua valendo. Pack de outro silo devolve NULL (não acha o pack).
--
-- COMO APLICAR: `psql -v ON_ERROR_STOP=1 -1 -f`. MIGRATION ANTES DO DEPLOY.
-- Volta atrás: 215_rollback.sql, só depois de voltar o backend.

-- NULL quando o pack não existe no silo (o Python devolve {} como antes).
CREATE FUNCTION public.pack_stats_essential(p_user_id uuid, p_pack_id uuid)
RETURNS jsonb
LANGUAGE sql STABLE SECURITY INVOKER SET search_path TO '' AS $$
  select case when exists (select 1 from public.packs p where p.id = p_pack_id and p.user_id = p_user_id) then (
    select jsonb_build_object(
      'totalSpend', round(coalesce(sum(l.spend), 0), 2),
      'uniqueAds', count(distinct nullif(l.ad_id, '')),
      'uniqueAdNames', count(distinct nullif(l.ad_name, '')),
      'uniqueCampaigns', count(distinct nullif(l.campaign_id, '')),
      'uniqueAdsets', count(distinct nullif(l.adset_id, '')))
    from (
      select m.ad_id, m.ad_name, m.campaign_id, m.adset_id, m.spend
      from public.ad_metrics m
      where m.user_id = p_user_id and m.pack_id = p_pack_id
      -- F5: anúncio ativo sem entrega só existe no inventário; conta nos totais, não no gasto.
      union all
      select i.ad_id, i.ad_name, i.campaign_id, i.adset_id, null
      from public.ad_pack_inventory i
      where i.user_id = p_user_id and i.pack_id = p_pack_id
    ) l)
  end;
$$;

-- Um valor só (text[]): sem o teto de 1.000 linhas do PostgREST.
CREATE FUNCTION public.pack_ad_ids(p_user_id uuid, p_pack_id uuid)
RETURNS text[]
LANGUAGE sql STABLE SECURITY INVOKER SET search_path TO '' AS $$
  select coalesce(array_agg(s.ad_id order by s.ad_id), '{}')
  from (
    select m.ad_id from public.ad_metrics m where m.user_id = p_user_id and m.pack_id = p_pack_id
    union
    select i.ad_id from public.ad_pack_inventory i where i.user_id = p_user_id and i.pack_id = p_pack_id
  ) s
  where s.ad_id <> '';
$$;

COMMENT ON FUNCTION public.pack_stats_essential(uuid, uuid) IS
  'Resumo do cartão do pack (totalSpend, uniqueAds, uniqueAdNames, uniqueCampaigns, uniqueAdsets) '
  'direto de ad_metrics do pack + inventário. NULL se o pack não é do silo. Ver 215.';
COMMENT ON FUNCTION public.pack_ad_ids(uuid, uuid) IS
  'ad_ids distintos do pack (ad_metrics do pack ∪ inventário), num valor só. Ver 215.';

REVOKE ALL ON FUNCTION public.pack_stats_essential(uuid, uuid) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.pack_ad_ids(uuid, uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.pack_stats_essential(uuid, uuid) TO authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.pack_ad_ids(uuid, uuid) TO authenticated, service_role;
