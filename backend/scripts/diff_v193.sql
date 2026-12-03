-- Diferencial da migration 193 contra as funções VIVAS (v171 da série, v184 do detalhe), em
-- produção, DENTRO DE UMA TRANSAÇÃO QUE TERMINA EM ROLLBACK: nada fica no banco.
--
-- Uso (da raiz do repo; o arquivo da migration sem BEGIN/COMMIT é gerado na hora):
--   sed -e '/^BEGIN;$/d' -e '/^COMMIT;$/d' supabase/migrations/193_corte_mql_por_linha.sql > /tmp/193_body.sql
--   psql "$PGCONN" -X -v ON_ERROR_STOP=1 -v uid=<user> -v a=<pack corte X> -v a2=<outro pack corte X> \
--        -v b=<pack corte Y> -v body=/tmp/193_body.sql -f backend/scripts/diff_v193.sql
--
-- Prova:
--   1. Série, packs que concordam (a, a2): v193 = v171, texto idêntico.
--   2. Série, packs que discordam (a, b): a v171 não afirma MQL nenhum; a v193, dia a dia e
--      grupo a grupo, é a soma da v171 de cada pack sozinho (cada um com o seu corte).
--   3. Detalhe: v193 sem `totals.mql_leadscore_min` = v184; e a chave é o corte dos packs
--      do grupo (um só pack → o dele; packs que discordam → null).
\set ON_ERROR_STOP on
begin;
set local statement_timeout = '180s';
\i :body
set local request.jwt.claim.sub = :'uid';

create temp table params on commit drop as
select current_date - 30 as d0, current_date - 1 as d1,
       array[:'a'::uuid, :'a2'::uuid] as concordam,
       array[:'a'::uuid, :'b'::uuid] as discordam;

-- Os 150 nomes com mais leads de CADA pack (senão um pack grande toma a amostra toda).
create temp table chaves on commit drop as
select array_agg(distinct k) as keys from (
  select x.k from unnest(array[:'a'::uuid, :'a2'::uuid, :'b'::uuid]) pid(id)
  cross join lateral (
    select coalesce(nullif(d.ad_name, ''), d.ad_id) as k
    from public.ad_performance_daily d, params p
    where d.user_id = :'uid'::uuid and d.pack_id = pid.id
      and d.date between p.d0 and p.d1 and cardinality(d.lead_scores) > 0
    group by 1 order by sum(cardinality(d.lead_scores)) desc limit 150
  ) x
) y;

\echo '--- 1: packs que concordam, série v193 = v171'
select
  public.fetch_manager_performance_series_v171(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.concordam, null, null, null, null, null, c.keys, 30)::text
  = public.fetch_manager_performance_series_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.concordam, null, null, null, null, null, c.keys, 30)::text as identica,
  cardinality(c.keys) as grupos
from params p, chaves c;

\echo '--- 2: packs que discordam'
create temp table s on commit drop as
select 'v171'::text as v, public.fetch_manager_performance_series_v171(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.discordam, null, null, null, null, null, c.keys, 30) as j from params p, chaves c
union all
select 'v193', public.fetch_manager_performance_series_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.discordam, null, null, null, null, null, c.keys, 30) from params p, chaves c
union all
select 'so_a', public.fetch_manager_performance_series_v171(:'uid'::uuid, p.d0, p.d1, 'ad_name', array[:'a'::uuid], null, null, null, null, null, c.keys, 30) from params p, chaves c
union all
select 'so_b', public.fetch_manager_performance_series_v171(:'uid'::uuid, p.d0, p.d1, 'ad_name', array[:'b'::uuid], null, null, null, null, null, c.keys, 30) from params p, chaves c;

with m as (
  select s.v, g.key as grp, e.i, nullif(e.x, 'null'::jsonb)::text::numeric as mqls
  from s, jsonb_each(s.j -> 'series_by_group') g, jsonb_array_elements(g.value -> 'mqls') with ordinality e(x, i)
),
w as (
  select grp, i,
    max(mqls) filter (where v = 'v171') as v171,
    max(mqls) filter (where v = 'v193') as v193,
    max(mqls) filter (where v = 'so_a') as so_a,
    max(mqls) filter (where v = 'so_b') as so_b
  from m group by grp, i
)
select
  count(*) as dias_grupo,
  count(*) filter (where v171 is not null) as v171_afirma_mql,
  count(*) filter (where v193 is distinct from (case when so_a is null and so_b is null then null else coalesce(so_a, 0) + coalesce(so_b, 0) end)) as divergencias,
  coalesce(sum(v193), 0) as mqls_v193
from w;

\echo '--- 3: detalhe (v184 x v193), por anúncio, dos dois packs que discordam'
-- O nome com mais leads, de preferência presente nos dois packs (o grupo misto).
create temp table nome on commit drop as
select d.ad_name as n
from public.ad_performance_daily d, params p
where d.user_id = :'uid'::uuid and d.pack_id = any(p.discordam) and d.date between p.d0 and p.d1 and d.ad_name is not null
group by d.ad_name
order by count(distinct d.pack_id) desc, sum(cardinality(d.lead_scores)) desc
limit 1;
create temp table e on commit drop as
select 'v184'::text as v, public.fetch_entity_performance_v184(:'uid'::uuid, p.d0, p.d1, 'ad_name', n.n, p.discordam, g.gb, true, 5, false, null) as j, g.gb from params p, nome n, (values ('ad_id'), ('entity')) g(gb)
union all
select 'v193', public.fetch_entity_performance_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', n.n, p.discordam, g.gb, true, 5, false, null), g.gb from params p, nome n, (values ('ad_id'), ('entity')) g(gb);

select gbs.gb,
  (select j from e where v = 'v184' and e.gb = gbs.gb) = (
    select jsonb_set(j, '{groups}', coalesce((select jsonb_agg(g #- '{totals,mql_leadscore_min}' order by o) from jsonb_array_elements(j -> 'groups') with ordinality x(g, o)), '[]'::jsonb))
    from e where v = 'v193' and e.gb = gbs.gb) as resto_igual,
  (select count(*) from e, jsonb_array_elements(e.j -> 'groups') g where e.v = 'v193' and e.gb = gbs.gb) as grupos,
  (select string_agg(distinct coalesce(g -> 'totals' ->> 'mql_leadscore_min', 'null'), ',') from e, jsonb_array_elements(e.j -> 'groups') g where e.v = 'v193' and e.gb = gbs.gb) as cortes,
  (select count(*) from e, jsonb_array_elements(e.j -> 'groups') g
    where e.v = 'v193' and e.gb = gbs.gb and gbs.gb = 'ad_id'
      and (g -> 'totals' -> 'mql_leadscore_min') is distinct from (
        select case when count(*) = 1 then to_jsonb(min(c.v)) else 'null'::jsonb end
        from (select distinct pk.mql_leadscore_min as v
              from jsonb_array_elements_text(g -> 'pack_ids') x(pid) join public.packs pk on pk.id = x.pid::uuid) c
      )) as corte_errado
from (values ('ad_id'), ('entity')) gbs(gb);

\echo '--- 4: grupo MISTO de verdade: o pack a2 ganha outro corte (só nesta transação)'
-- Em produção nenhum anúncio com lead junta packs de cortes diferentes; aqui o a2 passa
-- a cortar em 50 e o nome compartilhado por a e a2 vira o caso misto. O ROLLBACK desfaz.
update public.packs set mql_leadscore_min = 50 where id = :'a2'::uuid;
create temp table nome2 on commit drop as
select d.ad_name as n
from public.ad_performance_daily d, params p
where d.user_id = :'uid'::uuid and d.pack_id = any(p.concordam) and d.date between p.d0 and p.d1 and d.ad_name is not null
group by d.ad_name having count(distinct d.pack_id) = 2
order by sum(cardinality(d.lead_scores)) desc limit 1;
select n.n as nome,
  public.fetch_entity_performance_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', n.n, p.concordam, 'entity', false, 5, false, null) -> 'groups' -> 0 -> 'totals' -> 'mql_leadscore_min' as corte_do_grupo_misto,
  (select string_agg(distinct coalesce(g -> 'totals' ->> 'mql_leadscore_min', 'null'), ',' )
     from jsonb_array_elements(public.fetch_entity_performance_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', n.n, p.concordam, 'ad_id', false, 5, false, null) -> 'groups') g) as cortes_por_anuncio
from params p, nome2 n;
-- série do grupo misto: soma de cada pack com o seu corte (80 e 50)
with s2 as (
  select 'v193'::text as v, public.fetch_manager_performance_series_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.concordam, null, null, null, null, null, array[n.n], 30) as j from params p, nome2 n
  union all select 'so_a', public.fetch_manager_performance_series_v171(:'uid'::uuid, p.d0, p.d1, 'ad_name', array[:'a'::uuid], null, null, null, null, null, array[n.n], 30) from params p, nome2 n
  union all select 'so_a2', public.fetch_manager_performance_series_v171(:'uid'::uuid, p.d0, p.d1, 'ad_name', array[:'a2'::uuid], null, null, null, null, null, array[n.n], 30) from params p, nome2 n
),
m as (
  select s2.v, e.i, nullif(e.x, 'null'::jsonb)::text::numeric as q
  from s2, jsonb_each(s2.j -> 'series_by_group') g, jsonb_array_elements(g.value -> 'mqls') with ordinality e(x, i)
)
select count(*) filter (where v193 is distinct from (case when a is null and a2 is null then null else coalesce(a, 0) + coalesce(a2, 0) end)) as divergencias,
       sum(v193) as mqls
from (select i, max(q) filter (where v = 'v193') v193, max(q) filter (where v = 'so_a') a, max(q) filter (where v = 'so_a2') a2 from m group by i) x;

\echo '--- 5: 80 e 80.0 são o MESMO corte (os dois existem em produção)'
update public.packs set mql_leadscore_min = 50.0 where id = :'a'::uuid;
update public.packs set mql_leadscore_min = 50 where id = :'a2'::uuid;
select public.fetch_entity_performance_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', n.n, p.concordam, 'entity', false, 5, false, null) -> 'groups' -> 0 -> 'totals' -> 'mql_leadscore_min' as corte_50_e_50_0
from params p, nome2 n;

rollback;
