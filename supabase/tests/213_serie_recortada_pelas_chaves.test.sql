-- Teste da migration 213: a série do Manager lê só as linhas pedidas — e responde IGUAL.
--
-- COMO RODAR (lab com a 213 aplicada, nunca prod):
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/213_serie_recortada_pelas_chaves.test.sql
-- Tudo numa transação que termina em ROLLBACK. Sai com "213 OK" ou na primeira falha.
--
-- Diferencial: a versão da 195 (copiada abaixo como pg_temp.serie_antiga) contra a nova em
-- 19 casos sobre os 4 packs mais cheios do último mês de um usuário do lab — os 4 agrupamentos, 1 pack / 4 packs / sem pack,
-- chaves do topo (+ uma inexistente e uma em branco) e TODAS as chaves (o diagnóstico do
-- pack), cada filtro (conta, nome do anúncio, campanha, conjunto), conversão escolhida,
-- janelas de 1 a 30 dias, eixo cortado pelo início do período, chaves nulas e vazias.
-- A resposta (jsonb inteiro) tem de ser idêntica.
--
-- SABOTAGENS (cada uma tem de falhar no caso indicado):
--   1. Ramo ad_id agrupando por d.ad_name no lugar de d.ad_id                  → C02
--   2. Tirar o filtro de conta "(p_account_ids is null or ...)"                → C10
--   3. Filtro de campanha/conjunto anulado ("or true or exists (...)")         → C12
--   4. media devolvendo 'image' para todo anúncio                              → C01
--   5. Ramo sem pack escolhendo o MAIOR pack_id (order by ... desc)            → C07

\set ON_ERROR_STOP on
\set QUIET on
\pset tuples_only on
\pset format unaligned
BEGIN;
SET LOCAL timezone = 'UTC';
\set uid c08d94e8-9afa-492b-a041-1d8b55055953
SET LOCAL request.jwt.claims = '{"sub":"c08d94e8-9afa-492b-a041-1d8b55055953","role":"authenticated"}';

CREATE FUNCTION pg_temp.expect(p_label text, p_got text, p_want text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF p_got IS DISTINCT FROM p_want THEN
    RAISE EXCEPTION E'FALHOU %
   esperado: %
   obtido:   %', p_label, left(p_want, 300), left(p_got, 300);
  END IF;
END $$;

-- A versão da 195, para o diferencial.
CREATE OR REPLACE FUNCTION pg_temp.serie_antiga(p_user_id uuid, p_date_start date, p_date_stop date, p_group_by text DEFAULT 'ad_name'::text, p_pack_ids uuid[] DEFAULT NULL::uuid[], p_account_ids text[] DEFAULT NULL::text[], p_campaign_name_contains text DEFAULT NULL::text, p_adset_name_contains text DEFAULT NULL::text, p_ad_name_contains text DEFAULT NULL::text, p_action_type text DEFAULT NULL::text, p_group_keys text[] DEFAULT NULL::text[], p_window integer DEFAULT 5)
 RETURNS jsonb
 LANGUAGE plpgsql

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

  with requested_groups as (
    select distinct k as group_key
    from unnest(coalesce(p_group_keys, '{}'::text[])) k
    where nullif(trim(k), '') is not null
  ),
  axis as (
    select generate_series(v_axis_start, v_date_stop, interval '1 day')::date as d
  ),
  -- A seleção, SÓ na janela, resolvida no mapa (dedup cross-silo com a preferência da
  -- série antiga: vence o dono do pack compartilhado, o ator perde, desempate por uuid).
  keys as (
    select
      apm.ad_id,
      apm.date as date,
      apm.user_id,
      apm.pack_id
    from unnest(v_owners) as o(owner_id)
    join public.ad_performance_daily apm
      on apm.user_id = o.owner_id
     and apm.pack_id = any(p_pack_ids)
     and apm.date >= v_axis_start
     and apm.date <= v_date_stop
    where p_pack_ids is not null

    union all

    -- Sem selecao = o silo inteiro. Um anuncio-dia em dois packs sao duas linhas:
    -- o GROUP BY devolve uma, com um pack deterministico para o join seguinte.
    select am.ad_id, am.date, p_user_id as user_id,
           (array_agg(am.pack_id order by am.pack_id))[1] as pack_id
    from public.ad_performance_daily am
    where p_pack_ids is null
      and am.user_id = p_user_id
      and am.date >= v_axis_start
      and am.date <= v_date_stop
    group by am.ad_id, am.date
  ),
  sel as (
    select
      case
        when v_group_by = 'ad_id' then d.ad_id
        when v_group_by = 'ad_name' then coalesce(nullif(d.ad_name, ''), d.ad_id)
        when v_group_by = 'adset_id' then d.adset_id
        when v_group_by = 'campaign_id' then d.campaign_id
        else d.ad_id
      end as group_key,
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
    from keys k
    join public.ad_performance_daily d on d.user_id = k.user_id and d.pack_id = k.pack_id and d.ad_id = k.ad_id and d.date = k.date
    -- (171) o tipo de midia da variacao, pelo indice de cobertura (170)
    left join public.ads a on a.user_id = d.user_id and a.ad_id = d.ad_id
    where (p_account_ids is null or d.account_id = any(p_account_ids))
      and (p_ad_name_contains is null or p_ad_name_contains = ''
           or coalesce(d.ad_name, '') ilike '%' || p_ad_name_contains || '%')
      and (
        (coalesce(p_campaign_name_contains, '') = '' and coalesce(p_adset_name_contains, '') = '')
        or exists (
          select 1 from public.ad_metrics am where am.user_id = k.user_id and am.pack_id = k.pack_id and am.ad_id = k.ad_id and am.date = k.date
            and (coalesce(p_campaign_name_contains, '') = ''
                 or coalesce(am.campaign_name, '') ilike '%' || p_campaign_name_contains || '%')
            and (coalesce(p_adset_name_contains, '') = ''
                 or coalesce(am.adset_name, '') ilike '%' || p_adset_name_contains || '%')
        )
      )
  ),
  filtered as (
    select s.*
    from sel s
    join requested_groups rg on rg.group_key = s.group_key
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

-- Último dia do usuário com entrega de verdade (a cauda do lab é quase vazia) e os 4 packs
-- com mais impressões nos 30 dias que terminam nele.
SELECT max(date) AS stop FROM (SELECT date FROM public.ad_performance_daily WHERE user_id = :'uid'
                               GROUP BY 1 HAVING sum(impressions) > 1000000) t \gset
SELECT '{' || string_agg(pack_id::text, ',' ORDER BY pack_id) || '}' AS packs FROM (
  SELECT pack_id FROM public.ad_performance_daily
  WHERE user_id = :'uid' AND date > :'stop'::date - 30 AND date <= :'stop'::date GROUP BY 1 ORDER BY sum(impressions) DESC NULLS LAST, 1 LIMIT 4) t \gset
SELECT set_config('t.uid', :'uid', true) AS _u, set_config('t.stop', :'stop', true) AS _s \gset
SELECT '{' || pack_id || '}' AS pack1 FROM public.ad_performance_daily
WHERE user_id = :'uid' AND pack_id = ANY(:'packs'::uuid[]) GROUP BY pack_id ORDER BY count(*) DESC LIMIT 1 \gset
-- Valores de filtro que existem na janela de 14 dias (para o filtro recortar de verdade).
SELECT account_id AS acc FROM public.ad_performance_daily
WHERE user_id = :'uid' AND pack_id = ANY(:'packs'::uuid[]) AND date > :'stop'::date - 14
GROUP BY 1 ORDER BY count(*) DESC LIMIT 1 \gset
-- Campanha: o nome INTEIRO da de maior gasto (um prefixo casava com todas e o filtro não
-- cortava nada). Conjunto: prefixo de 6 letras do mais frequente (esse já corta).
SELECT campaign_name AS camp FROM public.ad_metrics
WHERE user_id = :'uid' AND pack_id = ANY(:'packs'::uuid[]) AND date > :'stop'::date - 5 AND date <= :'stop'::date AND campaign_name <> ''
GROUP BY 1 ORDER BY sum(spend) DESC NULLS LAST, 1 LIMIT 1 \gset
SELECT left(adset_name, 6) AS adset FROM public.ad_metrics
WHERE user_id = :'uid' AND pack_id = ANY(:'packs'::uuid[]) AND date > :'stop'::date - 5 AND adset_name <> ''
GROUP BY 1 ORDER BY count(*) DESC LIMIT 1 \gset
SELECT ck.key AS conv FROM public.ad_performance_daily d, unnest(d.conv_key_ids) k(id) JOIN public.conversion_keys ck ON ck.id = k.id
WHERE d.user_id = :'uid' AND d.pack_id = ANY(:'packs'::uuid[]) AND d.date > :'stop'::date - 5
GROUP BY 1 ORDER BY count(*) DESC LIMIT 1 \gset

-- Sem pack, um anúncio-dia que está em dois packs vira UMA linha: a cópia do MENOR pack_id.
-- O lab não tem anúncio-dia repetido entre packs, então essa escolha nunca apareceria na
-- resposta. Aqui os 20 anúncios-dia de maior gasto dos últimos 3 dias ganham uma cópia no
-- menor pack do usuário, com impressões a mais (o trigger do rollup monta a linha dela).
-- Dentro da transação; ROLLBACK no fim.
INSERT INTO public.ad_metrics
SELECT (jsonb_populate_record(am, jsonb_build_object('pack_id', mp.id, 'impressions', am.impressions + 1000))).*
FROM public.ad_metrics am, (SELECT id FROM public.packs WHERE user_id = :'uid' ORDER BY id LIMIT 1) mp
WHERE am.user_id = :'uid' AND am.date > :'stop'::date - 3 AND am.date <= :'stop'::date AND am.pack_id > mp.id
ORDER BY am.spend DESC NULLS LAST, am.ad_id, am.date LIMIT 20;
SELECT pg_temp.expect('C00.copias-criadas', (SELECT count(*) FROM (SELECT 1 FROM public.ad_performance_daily
  WHERE user_id = :'uid' AND date > :'stop'::date - 3 AND date <= :'stop'::date GROUP BY ad_id, date HAVING count(*) > 1) t)::text, '20');

CREATE TEMP TABLE casos (lbl text, gb text, packs uuid[], accs text[], camp text, adset text, adname text,
                         conv text, chaves text, win int, start_off int);
INSERT INTO casos VALUES
  ('C01', 'ad_name',     :'packs', null,         null,     null,      null,  null,    'topo',  5,  60),
  ('C02', 'ad_id',       :'packs', null,         null,     null,      null,  null,    'topo',  5,  60),
  ('C03', 'adset_id',    :'packs', null,         null,     null,      null,  null,    'topo',  5,  60),
  ('C04', 'campaign_id', :'packs', null,         null,     null,      null,  null,    'topo',  5,  60),
  ('C05', 'ad_name',     :'pack1', null,         null,     null,      null,  null,    'todas', 14, 60),
  ('C06', 'ad_id',       :'pack1', null,         null,     null,      null,  :'conv', 'todas', 14, 60),
  ('C07', 'ad_name',     null,     null,         null,     null,      null,  null,    'topo',  5,  60),
  ('C08', 'ad_id',       null,     null,         null,     null,      null,  null,    'topo',  5,  60),
  ('C09', 'adset_id',    null,     null,         null,     null,      null,  :'conv', 'topo',  7,  60),
  ('C10', 'ad_name',     :'packs', ARRAY[:'acc'], null,    null,      null,  null,    'topo',  5,  60),
  ('C11', 'ad_name',     :'packs', null,         null,     null,      'cdb', null,    'topo',  5,  60),
  ('C12', 'ad_name',     :'packs', null,         :'camp',  null,      null,  null,    'topo',  5,  60),
  ('C13', 'adset_id',    :'packs', null,         null,     :'adset',  null,  null,    'topo',  5,  60),
  ('C14', 'ad_name',     :'packs', null,         null,     null,      null,  :'conv', 'topo',  1,  60),
  ('C15', 'ad_name',     :'packs', null,         null,     null,      null,  :'conv', 'topo',  5,  2),
  ('C16', 'ad_name',     :'packs', null,         null,     null,      null,  null,    'nulas', 5,  60),
  ('C17', 'ad_name',     :'packs', null,         null,     null,      null,  null,    'vazias', 5, 60),
  ('C18', 'campaign_id', :'packs', null,         null,     null,      null,  :'conv', 'todas', 30, 60),
  ('C19', 'ad_id',       null,     null,         null,     null,      null,  null,    'todas', 3,  60);

DO $$
DECLARE
  c casos; v_stop date := current_setting('t.stop')::date; v_keys text[]; v_expr text;
  r_old jsonb; r_new jsonb; v_grupos int := 0; v_com_dado int := 0;
BEGIN
  FOR c IN SELECT * FROM casos ORDER BY lbl LOOP
    v_expr := CASE c.gb WHEN 'ad_id' THEN 'ad_id' WHEN 'ad_name' THEN 'coalesce(nullif(ad_name, ''''), ad_id)'
                        WHEN 'adset_id' THEN 'adset_id' ELSE 'campaign_id' END;
    IF c.chaves IN ('topo', 'todas') THEN
      EXECUTE format(
        'select coalesce(array_agg(k), ''{}'') from (select %s as k, sum(spend) s from public.ad_performance_daily
          where user_id = $1 and ($2::uuid[] is null or pack_id = any($2)) and date between $3 - ($4 - 1) and $3
          group by 1 order by 2 desc nulls last, 1 limit %s) t',
        v_expr, CASE WHEN c.chaves = 'topo' THEN '25' ELSE 'all' END)
      INTO v_keys USING current_setting('t.uid')::uuid, c.packs, v_stop, c.win;
      IF c.chaves = 'topo' THEN v_keys := v_keys || ARRAY['NAO_EXISTE', ' ']; END IF;
    ELSIF c.chaves = 'nulas' THEN v_keys := NULL;
    ELSE v_keys := ARRAY['', ' '];
    END IF;

    r_old := pg_temp.serie_antiga(current_setting('t.uid')::uuid, v_stop - c.start_off, v_stop, c.gb, c.packs, c.accs,
                                  c.camp, c.adset, c.adname, c.conv, v_keys, c.win);
    r_new := public.fetch_manager_performance_series_v195(current_setting('t.uid')::uuid, v_stop - c.start_off, v_stop, c.gb, c.packs, c.accs,
                                  c.camp, c.adset, c.adname, c.conv, v_keys, c.win);
    PERFORM pg_temp.expect(c.lbl || '.' || c.gb || '.' || c.chaves, r_new::text, r_old::text);
    -- O caso precisa ter dado de verdade (senão "igual" não prova nada), salvo os vazios.
    IF c.chaves NOT IN ('nulas', 'vazias') THEN
      PERFORM pg_temp.expect(c.lbl || '.tem-dado',
        (EXISTS (SELECT 1 FROM jsonb_each(r_new->'series_by_group') g, jsonb_array_elements(g.value->'impressions') x
                 WHERE x <> 'null'::jsonb))::text, 'true');
    END IF;
    v_grupos := v_grupos + (SELECT count(*) FROM jsonb_object_keys(r_new->'series_by_group'));
    v_com_dado := v_com_dado + (SELECT count(*) FROM jsonb_each(r_new->'series_by_group') g
                                WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(g.value->'impressions') x WHERE x <> 'null'::jsonb));
  END LOOP;
  RAISE NOTICE '213: % grupos comparados, % com dado', v_grupos, v_com_dado;
END $$;

\echo '213 OK — 19 casos idênticos à 195'
ROLLBACK;
