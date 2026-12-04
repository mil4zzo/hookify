-- Diferencial da migration 195 contra as funções VIVAS (v193 da série e do detalhe), em
-- produção, DENTRO DE UMA TRANSAÇÃO QUE TERMINA EM ROLLBACK: nada fica no banco.
--
-- Uso (da raiz do repo; o arquivo da migration sem BEGIN/COMMIT é gerado na hora):
--   sed -e '/^BEGIN;$/d' -e '/^COMMIT;$/d' supabase/migrations/195_corte_mql_regra_unica.sql > /tmp/195_body.sql
--   psql "$PGCONN" -X -v ON_ERROR_STOP=1 -v uid=<user> -v a=<pack corte X> -v a2=<outro pack corte X> \
--        -v b=<pack corte Y> -v body=/tmp/195_body.sql -f backend/scripts/diff_v195.sql
--
-- Prova:
--   1. Série, packs que concordam (a, a2): v195 = v193, texto idêntico.
--   2. Série, TODOS os packs com lead do usuário (discordam), janela de 30 dias = o período:
--      grupo a grupo, v195 = v193 quando os packs do grupo concordam; quando não, a única
--      diferença é MQL/CPMQL/% MQL nulos na v195 (a v193 somava cada pack com o seu corte).
--   3. Detalhe: v195 = v193, texto idêntico (a regra virou função, o resultado não muda).
--   4. Grupo MISTO forçado (a2 passa a cortar em 50 só nesta transação): série nula,
--      detalhe sem corte.
--   5. Tempo: série v193 × v195, packs que concordam e que discordam.
\set ON_ERROR_STOP on
begin;
set local statement_timeout = '300s';
\i :body
set local request.jwt.claim.sub = :'uid';

create temp table params on commit drop as
select current_date - 30 as d0, current_date - 1 as d1,
       array[:'a'::uuid, :'a2'::uuid] as concordam,
       (select array_agg(distinct d.pack_id) from public.ad_performance_daily d
         where d.user_id = :'uid'::uuid and d.date >= current_date - 30 and cardinality(d.lead_scores) > 0) as todos;

\echo '--- seleção "todos": packs e cortes'
select cardinality(p.todos) as packs,
       (select string_agg(distinct coalesce(pk.mql_leadscore_min::text, 'null'), ',') from public.packs pk where pk.id = any(p.todos)) as cortes
from params p;

-- Os nomes com mais leads de CADA pack (senão um pack grande toma a amostra toda).
create temp table chaves on commit drop as
select array_agg(distinct k) as keys from (
  select x.k from params p, unnest(p.todos) pid(id)
  cross join lateral (
    select coalesce(nullif(d.ad_name, ''), d.ad_id) as k
    from public.ad_performance_daily d
    where d.user_id = :'uid'::uuid and d.pack_id = pid.id
      and d.date between p.d0 and p.d1 and cardinality(d.lead_scores) > 0
    group by 1 order by sum(cardinality(d.lead_scores)) desc limit 40
  ) x
) y;

\echo '--- 1: packs que concordam, série v195 = v193'
select
  public.fetch_manager_performance_series_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.concordam, null, null, null, null, null, c.keys, 30)::text
  = public.fetch_manager_performance_series_v195(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.concordam, null, null, null, null, null, c.keys, 30)::text as identica,
  cardinality(c.keys) as grupos
from params p, chaves c;

\echo '--- 2: todos os packs (discordam), grupo a grupo'
create temp table s on commit drop as
select public.fetch_manager_performance_series_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.todos, null, null, null, null, null, c.keys, 30) as v193,
       public.fetch_manager_performance_series_v195(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.todos, null, null, null, null, null, c.keys, 30) as v195
from params p, chaves c;

-- Os packs de cada grupo no PERÍODO, e o corte deles pela regra.
create temp table grupo_packs on commit drop as
select coalesce(nullif(d.ad_name, ''), d.ad_id) as k,
       public.mql_cut_of_packs(array_agg(distinct d.pack_id)) as corte,
       count(distinct d.pack_id) as n_packs
from public.ad_performance_daily d, params p, chaves c
where d.user_id = :'uid'::uuid and d.pack_id = any(p.todos) and d.date between p.d0 and p.d1
  and coalesce(nullif(d.ad_name, ''), d.ad_id) = any(c.keys)
group by 1;

with g as (
  select k.key as k, s.v193 -> 'series_by_group' -> k.key as a, s.v195 -> 'series_by_group' -> k.key as b
  from s, jsonb_object_keys(s.v193 -> 'series_by_group') k(key)
)
select
  count(*) as grupos,
  count(*) filter (where gp.corte is not null) as grupos_com_corte,
  count(*) filter (where gp.corte is null and gp.n_packs > 1) as grupos_mistos,
  count(*) filter (where gp.corte is not null and g.a <> g.b) as divergencia_em_grupo_puro,
  count(*) filter (where gp.corte is null and (g.a - 'mqls' - 'cpmql' - 'mql_rate') <> (g.b - 'mqls' - 'cpmql' - 'mql_rate')) as outra_metrica_mudou,
  count(*) filter (where gp.corte is null and exists (
    select 1 from jsonb_array_elements(g.b -> 'mqls') x where x <> 'null'::jsonb)) as misto_com_mql_na_v195,
  count(*) filter (where gp.corte is null and exists (
    select 1 from jsonb_array_elements(g.a -> 'mqls') x where x <> 'null'::jsonb)) as misto_com_mql_na_v193
from g left join grupo_packs gp on gp.k = g.k;

\echo '--- 3: detalhe v195 = v193 (nome com mais packs; por anúncio e por entidade)'
create temp table nome on commit drop as
select d.ad_name as n
from public.ad_performance_daily d, params p
where d.user_id = :'uid'::uuid and d.pack_id = any(p.todos) and d.date between p.d0 and p.d1 and d.ad_name is not null
group by d.ad_name
order by count(distinct d.pack_id) desc, sum(cardinality(d.lead_scores)) desc
limit 1;
select g.gb,
  public.fetch_entity_performance_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', n.n, p.todos, g.gb, true, 5, false, null)::text
  = public.fetch_entity_performance_v195(:'uid'::uuid, p.d0, p.d1, 'ad_name', n.n, p.todos, g.gb, true, 5, false, null)::text as identico
from params p, nome n, (values ('ad_id'), ('entity')) g(gb);

\echo '--- 4: grupo MISTO forçado: o pack a2 passa a cortar em 50 (só nesta transação)'
update public.packs set mql_leadscore_min = 50 where id = :'a2'::uuid;
create temp table nome2 on commit drop as
select d.ad_name as n
from public.ad_performance_daily d, params p
where d.user_id = :'uid'::uuid and d.pack_id = any(p.concordam) and d.date between p.d0 and p.d1 and d.ad_name is not null
group by d.ad_name having count(distinct d.pack_id) = 2
order by sum(cardinality(d.lead_scores)) desc limit 1;
select n.n as nome,
  (select count(*) from jsonb_array_elements(
     public.fetch_manager_performance_series_v195(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.concordam, null, null, null, null, null, array[n.n], 30)
       -> 'series_by_group' -> n.n -> 'mqls') x where x <> 'null'::jsonb) as dias_com_mql_v195,
  (select count(*) from jsonb_array_elements(
     public.fetch_manager_performance_series_v193(:'uid'::uuid, p.d0, p.d1, 'ad_name', p.concordam, null, null, null, null, null, array[n.n], 30)
       -> 'series_by_group' -> n.n -> 'mqls') x where x <> 'null'::jsonb) as dias_com_mql_v193,
  public.fetch_entity_performance_v195(:'uid'::uuid, p.d0, p.d1, 'ad_name', n.n, p.concordam, 'entity', false, 5, false, null)
    -> 'groups' -> 0 -> 'totals' -> 'mql_leadscore_min' as corte_do_grupo_misto
from params p, nome2 n;
update public.packs set mql_leadscore_min = 80 where id = :'a2'::uuid;

\echo '--- 5: tempo da série (ms), 3 rodadas cada'
create temp table tempos (v text, sel text, ms numeric) on commit drop;
do $$
declare p record; c record; t0 timestamptz; r int; f text; sel text; packs uuid[];
begin
  select * into p from params;
  select * into c from chaves;
  for r in 1..3 loop
    foreach f in array array['fetch_manager_performance_series_v193', 'fetch_manager_performance_series_v195'] loop
      foreach sel in array array['concordam', 'todos'] loop
        packs := case when sel = 'concordam' then p.concordam else p.todos end;
        t0 := clock_timestamp();
        execute format('select public.%I($1, $2, $3, %L, $4, null, null, null, null, null, $5, 5)', f, 'ad_name')
          using current_setting('request.jwt.claim.sub')::uuid, p.d0, p.d1, packs, c.keys;
        insert into tempos values (f, sel, extract(epoch from clock_timestamp() - t0) * 1000);
      end loop;
    end loop;
  end loop;
end $$;
select right(v, 4) as versao, sel, round(min(ms)) as min_ms, round(max(ms)) as max_ms from tempos group by 1, 2 order by 2, 1;

rollback;
