-- 213 — A série do Manager (sparkline por linha) lê só as linhas pedidas.
--
-- ACHADO (pg_stat_statements desde 16/09, medido em 07/12): `fetch_manager_rankings_series_v2`
-- (wrapper de `fetch_manager_performance_series_v195`) somou ~17,6 mil chamadas, ~1.480 s e
-- ~24,5 mil páginas POR CHAMADA. O Manager pede a série das ~25 linhas visíveis (e de novo a
-- cada rolagem), mas a função montava a janela do PACK INTEIRO antes de filtrar: lia cada
-- anúncio-dia no rollup, relia a MESMA linha pela PK e consultava `ads` (tipo de mídia) uma
-- vez por anúncio-dia — para só no fim ficar com as chaves pedidas. Nos 4 packs do EI.33:
-- 81,5 mil páginas por chamada, quase tudo em cache (custo de CPU, não de disco).
--
-- O QUE MUDA (só o corpo; assinatura, grants e resposta iguais):
--   1. Uma passada no rollup, já filtrada pelas chaves pedidas. Agrupado por anúncio, a
--      chave entra no índice (user, pack, ad, date); nos outros agrupamentos ela sai da
--      própria linha lida, sem segunda leitura.
--   2. `ads` consultado uma vez por anúncio distinto (MATERIALIZED), não por anúncio-dia.
--   3. Sem chave pedida: devolve a resposta vazia de sempre, sem ler nada.
-- Os filtros (conta, nome do anúncio, campanha/conjunto), o corte de MQL por grupo (195),
-- a regra de imagem (171) e o ramo "sem packs" seguem iguais.
--
-- Diferencial contra a versão da 195 em supabase/tests/213_serie_recortada_pelas_chaves.test.sql.
-- Aplicar: psql -v ON_ERROR_STOP=1 -1 -f (é só CREATE OR REPLACE; ordem com deploy indiferente).

CREATE OR REPLACE FUNCTION public.fetch_manager_performance_series_v195(p_user_id uuid, p_date_start date, p_date_stop date, p_group_by text DEFAULT 'ad_name'::text, p_pack_ids uuid[] DEFAULT NULL::uuid[], p_account_ids text[] DEFAULT NULL::text[], p_campaign_name_contains text DEFAULT NULL::text, p_adset_name_contains text DEFAULT NULL::text, p_ad_name_contains text DEFAULT NULL::text, p_action_type text DEFAULT NULL::text, p_group_keys text[] DEFAULT NULL::text[], p_window integer DEFAULT 5)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
 SET plan_cache_mode TO 'force_custom_plan'
 SET work_mem TO '32MB'
AS $function$
declare
  v_group_by text := lower(coalesce(p_group_by, 'ad_name'));
  v_date_start date := least(p_date_start, p_date_stop);
  v_date_stop date := greatest(p_date_start, p_date_stop);
  v_window integer := greatest(1, least(coalesce(p_window, 5), 30));
  v_axis_start date;
  v_selected_key text := trim(coalesce(p_action_type, ''));
  v_key_id integer := null;
  v_result jsonb;
  v_owners uuid[];
  v_keys text[];
  v_requested integer;
begin
  if auth.uid() is distinct from p_user_id then
    raise exception 'Forbidden: p_user_id must match auth.uid()'
      using errcode = '42501';
  end if;

  if p_pack_ids is null then
    v_owners := array[p_user_id];
  else
    select array_agg(distinct a.owner_id), count(distinct a.pack_id)
      into v_owners, v_requested
    from public.resolve_pack_access(p_pack_ids, p_user_id) a;
    if coalesce(v_requested, 0) < (select count(distinct x) from unnest(p_pack_ids) x) then
      raise exception 'Forbidden: pack inacessivel na selecao'
        using errcode = '42501';
    end if;
    if v_owners is null or array_length(v_owners, 1) is null then
      v_owners := array[p_user_id];
    end if;
  end if;

  if v_group_by not in ('ad_id', 'ad_name', 'adset_id', 'campaign_id') then
    raise exception 'Invalid p_group_by: %, expected ad_id|ad_name|adset_id|campaign_id', v_group_by
      using errcode = '22023';
  end if;

  -- Normalização da chave pedida, idêntica à série antiga (sem prefixo = 'conversion:').
  if v_selected_key <> '' and v_selected_key not like 'conversion:%' and v_selected_key not like 'action:%' then
    v_selected_key := 'conversion:' || v_selected_key;
  end if;
  if v_selected_key <> '' then
    select id into v_key_id from public.conversion_keys where key = v_selected_key;
  end if;

  -- Resolucao com heranca: pack sobrescreve o padrao do usuario (ver funcao).
  v_axis_start := greatest(v_date_start, (v_date_stop - (v_window - 1)));

  -- (213) Sem chave pedida não há série a montar (a resposta de antes era a mesma: vazia).
  v_keys := array(select distinct k from unnest(coalesce(p_group_keys, '{}'::text[])) k
                  where nullif(trim(k), '') is not null);
  if cardinality(v_keys) = 0 then
    return jsonb_build_object('series_by_group', '{}'::jsonb, 'window', v_window);
  end if;

  with requested_groups as (
    select unnest(v_keys) as group_key
  ),
  axis as (
    select generate_series(v_axis_start, v_date_stop, interval '1 day')::date as d
  ),
  -- (213) Uma passada só, recortada pelas CHAVES PEDIDAS antes de qualquer busca por linha.
  -- Antes: a janela do pack inteiro era relida linha a linha (PK de novo) e cada anúncio-dia
  -- consultava `ads`, para só no fim ficar com as ~25 linhas visíveis — 81 mil páginas por
  -- chamada nos 4 packs do EI.33, a cada rolagem da tabela.
  rows_ as (
    -- Com packs, agrupado por anúncio: a chave entra no índice (user, pack, ad, date).
    select d.ad_id as group_key, d.user_id, d.pack_id, d.ad_id, d.date, d.account_id, d.ad_name,
           d.impressions, d.clicks, d.inline_link_clicks, d.spend, d.lpv, d.plays, d.thruplays, d.reach,
           d.hook_value, d.scroll_stop_value, d.hold_rate, d.video_watched_p50, d.video_watched_p75,
           d.conv_values, d.conv_key_ids, d.lead_scores, d.lead_qtys
    from unnest(v_owners) as o(owner_id)
    join public.ad_performance_daily d
      on d.user_id = o.owner_id
     and d.pack_id = any(p_pack_ids)
     and d.ad_id = any(v_keys)
     and d.date >= v_axis_start
     and d.date <= v_date_stop
    where p_pack_ids is not null and v_group_by = 'ad_id'

    union all

    -- Com packs, outros agrupamentos: a chave sai da própria linha lida.
    select g.group_key, d.user_id, d.pack_id, d.ad_id, d.date, d.account_id, d.ad_name,
           d.impressions, d.clicks, d.inline_link_clicks, d.spend, d.lpv, d.plays, d.thruplays, d.reach,
           d.hook_value, d.scroll_stop_value, d.hold_rate, d.video_watched_p50, d.video_watched_p75,
           d.conv_values, d.conv_key_ids, d.lead_scores, d.lead_qtys
    from unnest(v_owners) as o(owner_id)
    join public.ad_performance_daily d
      on d.user_id = o.owner_id
     and d.pack_id = any(p_pack_ids)
     and d.date >= v_axis_start
     and d.date <= v_date_stop
    cross join lateral (select case
        when v_group_by = 'ad_name' then coalesce(nullif(d.ad_name, ''), d.ad_id)
        when v_group_by = 'adset_id' then d.adset_id
        else d.campaign_id
      end as group_key) g
    where p_pack_ids is not null and v_group_by <> 'ad_id'
      and g.group_key = any(v_keys)

    union all

    -- Sem selecao = o silo inteiro. Um anuncio-dia em dois packs sao duas linhas:
    -- o GROUP BY devolve uma, com um pack deterministico para o join seguinte.
    select g.group_key, d.user_id, d.pack_id, d.ad_id, d.date, d.account_id, d.ad_name,
           d.impressions, d.clicks, d.inline_link_clicks, d.spend, d.lpv, d.plays, d.thruplays, d.reach,
           d.hook_value, d.scroll_stop_value, d.hold_rate, d.video_watched_p50, d.video_watched_p75,
           d.conv_values, d.conv_key_ids, d.lead_scores, d.lead_qtys
    from (
      select am.ad_id, am.date, (array_agg(am.pack_id order by am.pack_id))[1] as pack_id
      from public.ad_performance_daily am
      where p_pack_ids is null
        and am.user_id = p_user_id
        and am.date >= v_axis_start
        and am.date <= v_date_stop
        and (v_group_by <> 'ad_id' or am.ad_id = any(v_keys))
      group by am.ad_id, am.date
    ) k
    join public.ad_performance_daily d
      on d.user_id = p_user_id and d.pack_id = k.pack_id and d.ad_id = k.ad_id and d.date = k.date
    cross join lateral (select case
        when v_group_by = 'ad_id' then d.ad_id
        when v_group_by = 'ad_name' then coalesce(nullif(d.ad_name, ''), d.ad_id)
        when v_group_by = 'adset_id' then d.adset_id
        else d.campaign_id
      end as group_key) g
    where g.group_key = any(v_keys)
  ),
  kept as (
    select r.*
    from rows_ r
    where (p_account_ids is null or r.account_id = any(p_account_ids))
      and (p_ad_name_contains is null or p_ad_name_contains = ''
           or coalesce(r.ad_name, '') ilike '%' || p_ad_name_contains || '%')
      and (
        (coalesce(p_campaign_name_contains, '') = '' and coalesce(p_adset_name_contains, '') = '')
        or exists (
          select 1 from public.ad_metrics am where am.user_id = r.user_id and am.pack_id = r.pack_id and am.ad_id = r.ad_id and am.date = r.date
            and (coalesce(p_campaign_name_contains, '') = ''
                 or coalesce(am.campaign_name, '') ilike '%' || p_campaign_name_contains || '%')
            and (coalesce(p_adset_name_contains, '') = ''
                 or coalesce(am.adset_name, '') ilike '%' || p_adset_name_contains || '%')
        )
      )
  ),
  -- (213) o tipo de mídia uma vez por anúncio, não uma por anúncio-dia.
  media as materialized (
    select a.user_id, a.ad_id, a.media_type
    from public.ads a
    where (a.user_id, a.ad_id) in (select distinct k.user_id, k.ad_id from kept k)
  ),
  filtered as (
    select
      d.group_key,
      d.date,
      d.impressions, d.clicks, d.inline_link_clicks, d.spend, d.lpv,
      -- (171) anuncio de IMAGEM nao contribui para metrica de video: com plays em 0,
      -- o dia sai NULL na serie ("nao se aplica"), nao 0.
      case when a.media_type = 'image' then 0 else d.plays end as plays, case when a.media_type = 'image' then 0 else d.thruplays end as thruplays, d.reach,
      case when a.media_type = 'image' then 0 else d.hook_value end as hook_value, case when a.media_type = 'image' then 0 else d.scroll_stop_value end as scroll_stop_value, case when a.media_type = 'image' then 0 else d.hold_rate end as hold_rate,
      case when a.media_type = 'image' then 0 else d.video_watched_p50 end as video_watched_p50, case when a.media_type = 'image' then 0 else d.video_watched_p75 end as video_watched_p75,
      coalesce(d.conv_values[array_position(d.conv_key_ids, v_key_id)], 0)::numeric as results,
      d.lead_scores,
      d.lead_qtys,
      -- (195) o pack da linha de dado; o corte vem do GRUPO (group_cut)
      d.pack_id
    from kept d
    left join media a on a.user_id = d.user_id and a.ad_id = d.ad_id
  ),
  -- (195) Um corte por grupo, pela regra unica, sobre os packs do grupo NA JANELA: um so
  -- valor -> ele; valores diferentes (NULL conta como valor) -> sem corte. Sem packs na
  -- consulta: sem corte. A JANELA, nao o periodo: o grupo misto no periodo e puro na
  -- janela tem os dias da janela vindos de packs que concordam (numero honesto), e a
  -- tela nem desenha o sparkline da linha sem corte. Olhar o periodo custou +0,6 s na
  -- selecao com cortes diferentes (medido em 03/12, 19 packs) por um caso que nao existe.
  group_cut as (
    select f.group_key,
           case when p_pack_ids is null then null
                else public.mql_cut_of_packs(array_agg(distinct f.pack_id)) end as mql_min
    from filtered f
    group by f.group_key
  ),
  daily as (
    select
      f.group_key,
      f.date,
      sum(f.impressions)::bigint as impressions,
      sum(f.clicks)::bigint as clicks,
      sum(f.inline_link_clicks)::bigint as inline_link_clicks,
      sum(f.spend)::numeric as spend,
      sum(f.lpv)::bigint as lpv,
      sum(f.plays)::bigint as plays,
      sum(f.thruplays)::bigint as thruplays,
      sum(f.reach)::bigint as reach,
      sum(f.hook_value * f.plays)::numeric as hook_wsum,
      sum(f.scroll_stop_value * f.plays)::numeric as scroll_stop_wsum,
      sum(f.hold_rate * f.plays)::numeric as hold_rate_wsum,
      sum(f.video_watched_p50 * f.plays)::numeric as video_watched_p50_wsum,
      sum(f.video_watched_p75 * f.plays)::numeric as video_watched_p75_wsum,
      sum(f.results)::numeric as results,
      -- histograma: MQLs = soma das quantidades com score >= corte; soma = Σ score×qty;
      -- contagem = Σ qty. Idêntico a contar/somar o array cru, sem desempacotar 1 KB.
      -- (195) o corte do GRUPO; grupo que junta packs de cortes diferentes -> null.
      -- Com os packs concordando e a conta da v193 (e da v171).
      sum(case when gc.mql_min is null then null
               else coalesce((select sum(s.q) from unnest(f.lead_scores, f.lead_qtys) as s(v, q) where s.v >= gc.mql_min), 0)
          end)::bigint as mql_count,
      sum(coalesce((select sum(s.v * s.q) from unnest(f.lead_scores, f.lead_qtys) as s(v, q)), 0))::numeric as leadscore_sum,
      sum(coalesce((select sum(s.q) from unnest(f.lead_qtys) as s(q)), 0))::bigint as leadscore_count
    from filtered f
    join group_cut gc on gc.group_key = f.group_key
    group by f.group_key, f.date
  ),
  series_by_group as (
    select
      rg.group_key,
      jsonb_build_object(
        'axis', jsonb_agg(to_char(a.d, 'YYYY-MM-DD') order by a.d),
        'hook', jsonb_agg(case when coalesce(d.plays, 0) > 0 then d.hook_wsum / d.plays else null end order by a.d),
        'scroll_stop', jsonb_agg(case when coalesce(d.plays, 0) > 0 then d.scroll_stop_wsum / d.plays else null end order by a.d),
        'hold_rate', jsonb_agg(case when coalesce(d.plays, 0) > 0 then d.hold_rate_wsum / d.plays else null end order by a.d),
        'video_watched_p50', jsonb_agg(case when coalesce(d.plays, 0) > 0 then d.video_watched_p50_wsum / d.plays else null end order by a.d),
        'video_watched_p75', jsonb_agg(case when coalesce(d.plays, 0) > 0 then d.video_watched_p75_wsum / d.plays else null end order by a.d),
        'spend', jsonb_agg(case when coalesce(d.spend, 0) <> 0 then d.spend else null end order by a.d),
        'clicks', jsonb_agg(case when coalesce(d.clicks, 0) <> 0 then d.clicks else null end order by a.d),
        'inline_link_clicks', jsonb_agg(case when coalesce(d.inline_link_clicks, 0) <> 0 then d.inline_link_clicks else null end order by a.d),
        'ctr', jsonb_agg(case when coalesce(d.impressions, 0) > 0 then d.clicks::numeric / d.impressions else null end order by a.d),
        'connect_rate', jsonb_agg(case when coalesce(d.inline_link_clicks, 0) > 0 then d.lpv::numeric / d.inline_link_clicks else null end order by a.d),
        'lpv', jsonb_agg(coalesce(d.lpv, 0) order by a.d),
        'impressions', jsonb_agg(case when coalesce(d.impressions, 0) <> 0 then d.impressions else null end order by a.d),
        'plays', jsonb_agg(case when coalesce(d.plays, 0) <> 0 then d.plays else null end order by a.d),
        'thruplays', jsonb_agg(case when coalesce(d.thruplays, 0) <> 0 then d.thruplays else null end order by a.d),
        'reach', jsonb_agg(case when coalesce(d.reach, 0) <> 0 then d.reach else null end order by a.d),
        'cpm', jsonb_agg(case when coalesce(d.impressions, 0) > 0 then (d.spend * 1000.0) / d.impressions else null end order by a.d),
        'cpc', jsonb_agg(case when coalesce(d.clicks, 0) > 0 then d.spend / d.clicks else null end order by a.d),
        'cplc', jsonb_agg(case when coalesce(d.inline_link_clicks, 0) > 0 then d.spend / d.inline_link_clicks else null end order by a.d),
        'website_ctr', jsonb_agg(case when coalesce(d.impressions, 0) > 0 then d.inline_link_clicks::numeric / d.impressions else null end order by a.d),
        'conversions', jsonb_agg(
          case
            when v_selected_key <> '' then jsonb_build_object(v_selected_key, coalesce(d.results, 0))
            else '{}'::jsonb
          end
          order by a.d
        ),
        'cpmql', jsonb_agg(
          case
            when coalesce(d.mql_count, 0) > 0 and coalesce(d.spend, 0) > 0 then d.spend / d.mql_count
            else null
          end
          order by a.d
        ),
        'mqls', jsonb_agg(
          case when coalesce(d.mql_count, 0) > 0 then d.mql_count else null end
          order by a.d
        ),
        'leadscore_avg', jsonb_agg(
          case
            when coalesce(d.leadscore_count, 0) > 0 then d.leadscore_sum / d.leadscore_count
            else null
          end
          order by a.d
        ),
        -- Taxa de qualificação do dia: MQLs sobre o TOTAL de leads (escala 0-1).
        'mql_rate', jsonb_agg(
          case
            when d.mql_count is not null and coalesce(d.leadscore_count, 0) > 0
              then d.mql_count::numeric / d.leadscore_count
            else null
          end
          order by a.d
        )
      ) as series
    from requested_groups rg
    cross join axis a
    left join daily d
      on d.group_key = rg.group_key
     and d.date = a.d
    group by rg.group_key
  )
  select jsonb_build_object(
    'series_by_group', coalesce(
      (select jsonb_object_agg(sbg.group_key, sbg.series order by sbg.group_key) from series_by_group sbg),
      '{}'::jsonb
    ),
    'window', v_window
  )
  into v_result;

  return coalesce(v_result, jsonb_build_object('series_by_group', '{}'::jsonb, 'window', v_window));
end;
$function$

;
