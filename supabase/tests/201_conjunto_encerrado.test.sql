-- ===========================================================================
-- Teste da migration 201 — conjunto/campanha com data final vencida = ENCERRADO
-- ===========================================================================
--
-- O diferencial (v184 × v201 no laboratório, com end_time sorteado em 30% dos
-- conjuntos e 10% das campanhas) prova que SÓ status, active_count, ended_count e
-- ended_at mudam, e que active_count cai exatamente ended_count. Este arquivo cobre
-- as regras que o sorteio não garante:
--
-- E1. Ativo sob conjunto vencido vira ENDED, com a data.
-- E2. Ativo sob CAMPANHA vencida (conjunto sem data) também.
-- E3. Data final no FUTURO não encerra.
-- E4. PAUSADO sob conjunto vencido continua PAUSED (só o ativo muda).
-- E5. Criativo: ended_count, active_count e a data mais recente.
-- E6. Aba de conjunto e de campanha: a linha É a entidade.
--
-- O TESTE NÃO É VAZIO: a mesma conta pela v184 dá o "ativo" de antes (E1/E5/E6).
--
-- COMO RODAR (só no laboratório, exige a 201 e a v184 aplicadas)
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/201_conjunto_encerrado.test.sql
-- ===========================================================================

BEGIN;

CREATE FUNCTION pg_temp.expect(rotulo text, obtido text, esperado text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF obtido IS DISTINCT FROM esperado THEN
    RAISE EXCEPTION 'FALHOU %: obtido=% esperado=%', rotulo, left(obtido, 400), left(esperado, 400);
  END IF;
END $$;

\set u  '''00000000-0000-4000-8000-000000000201'''
\set p  '''11111111-1111-4111-8111-000000002011'''

INSERT INTO auth.users (id) VALUES (:u::uuid) ON CONFLICT DO NOTHING;

INSERT INTO public.packs (id, user_id, name, level, adaccount_id, date_start, date_stop, ad_ids) VALUES
  (:p::uuid, :u::uuid, 'lab 201 encerrado', 'ad', 'act_201', '2026-09-01', '2026-09-02', ARRAY[]::text[]);

-- Campanha c1: conjuntos s-venc (vencido), s-fut (data no futuro), s-sem (sem data).
-- Campanha c2 (vencida): conjunto s-c2 sem data própria.
-- Criativo "Peça": a1 (ativo, s-venc), a2 (ativo, s-fut), a3 (pausado, s-venc),
--                  a4 (ativo, s-c2), a5 (ativo, s-sem).
INSERT INTO public.ads (ad_id, user_id, ad_name, account_id, adset_id, adset_name, campaign_id, campaign_name,
                        effective_status, media_type)
SELECT x.ad_id, :u::uuid, 'Peça', 'act_201', x.adset, x.adset, x.camp, x.camp, x.st, 'video'
FROM (VALUES
  ('t201-a1', 's-venc', 'c1', 'ACTIVE'),
  ('t201-a2', 's-fut',  'c1', 'ACTIVE'),
  ('t201-a3', 's-venc', 'c1', 'PAUSED'),
  ('t201-a4', 's-c2',   'c2', 'ACTIVE'),
  ('t201-a5', 's-sem',  'c1', 'ACTIVE')
) AS x(ad_id, adset, camp, st);

INSERT INTO public.parent_entities (user_id, entity_id, level, account_id, campaign_id, effective_status, end_time) VALUES
  (:u::uuid, 'c1',     'campaign', 'act_201', null, 'ACTIVE', null),
  (:u::uuid, 'c2',     'campaign', 'act_201', null, 'ACTIVE', '2026-11-01 12:00+00'),
  (:u::uuid, 's-venc', 'adset',    'act_201', 'c1', 'ACTIVE', '2026-11-09 23:00+00'),
  (:u::uuid, 's-fut',  'adset',    'act_201', 'c1', 'ACTIVE', now() + interval '30 days'),
  (:u::uuid, 's-sem',  'adset',    'act_201', 'c1', 'ACTIVE', null),
  (:u::uuid, 's-c2',   'adset',    'act_201', 'c2', 'ACTIVE', null);

INSERT INTO public.ad_metrics (id, user_id, pack_id, ad_id, date, ad_name, account_id, campaign_id, campaign_name,
    adset_id, adset_name, spend, impressions, clicks, inline_link_clicks, lpv, reach, frequency)
SELECT '2026-09-01-' || a.ad_id, :u::uuid, :p::uuid, a.ad_id, '2026-09-01'::date, 'Peça', 'act_201',
       a.campaign_id, a.campaign_id, a.adset_id, a.adset_id, 10, 1000, 10, 8, 5, 1000, 1.0
FROM public.ads a WHERE a.user_id = :u::uuid;

CREATE FUNCTION pg_temp.chama(p_fn text, p_group text) RETURNS json
LANGUAGE plpgsql AS $$
DECLARE r json;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', '00000000-0000-4000-8000-000000000201', 'role', 'authenticated')::text, true);
  EXECUTE format($q$
    SELECT coalesce(json_agg(v), '[]') FROM public.%I('00000000-0000-4000-8000-000000000201'::uuid,
      '2026-09-01'::date, '2026-09-02'::date, %L, ARRAY['11111111-1111-4111-8111-000000002011']::uuid[],
      null, null, null, null, null, true, false, 500, 0, 'spend', null, false, null, null) v $q$, p_fn, p_group)
  INTO r;
  RETURN r;
END $$;

CREATE FUNCTION pg_temp.juntar(partes json) RETURNS json
LANGUAGE sql AS $$
  SELECT CASE WHEN count(*) FILTER (WHERE x::jsonb ? 'row_count') = 1 THEN
    ((jsonb_agg(x::jsonb) FILTER (WHERE x::jsonb ? 'row_count')) -> 0
      || jsonb_build_object('data_columns', coalesce(jsonb_agg(x::jsonb) FILTER (WHERE NOT x::jsonb ? 'row_count'), '[]')))::json
  END
  FROM json_array_elements(partes) x
$$;

CREATE FUNCTION pg_temp.linhas(p json) RETURNS TABLE (i integer, linha jsonb)
LANGUAGE sql AS $$
  SELECT (p->'row_order'->>(k - 1))::integer, jsonb_object_agg(c.key, (c.value::jsonb) -> (k - 1))
  FROM generate_series(1, (p->>'row_count')::integer) k
  CROSS JOIN LATERAL json_array_elements(p->'data_columns') b
  CROSS JOIN LATERAL json_each(b) c
  GROUP BY k
$$;

CREATE TEMP TABLE r ON COMMIT DROP AS
SELECT aba, fn, pg_temp.juntar(pg_temp.chama('fetch_manager_rankings_' || fn, aba)) AS out
FROM unnest(ARRAY['ad_name', 'ad_id', 'adset_id', 'campaign_id']) aba
CROSS JOIN unnest(ARRAY['v184', 'v201']) fn;

CREATE TEMP TABLE l ON COMMIT DROP AS
SELECT r.aba, r.fn, x.linha FROM r CROSS JOIN LATERAL pg_temp.linhas(r.out) x;

-- campo de uma linha: no grão do anúncio pela variação, nos outros pela chave do grupo
CREATE FUNCTION pg_temp.c(p_aba text, p_fn text, p_chave text, p_campo text) RETURNS text
LANGUAGE sql AS $$
  SELECT coalesce(linha->>p_campo, '<nulo>') FROM l
  WHERE aba = p_aba AND fn = p_fn
    AND (CASE WHEN p_aba = 'ad_id' THEN linha->>'ad_id' ELSE linha->>'group_key' END) = p_chave
$$;

-- E1. ativo sob conjunto vencido
SELECT pg_temp.expect('E1.status',  pg_temp.c('ad_id', 'v201', 't201-a1', 'effective_status'), 'ENDED');
SELECT pg_temp.expect('E1.data',    left(pg_temp.c('ad_id', 'v201', 't201-a1', 'ended_at'), 10), '2026-11-09');
SELECT pg_temp.expect('E1.v184-dizia-ativo', pg_temp.c('ad_id', 'v184', 't201-a1', 'effective_status'), 'ACTIVE');
-- E2. ativo sob campanha vencida
SELECT pg_temp.expect('E2.status',  pg_temp.c('ad_id', 'v201', 't201-a4', 'effective_status'), 'ENDED');
SELECT pg_temp.expect('E2.data',    left(pg_temp.c('ad_id', 'v201', 't201-a4', 'ended_at'), 10), '2026-11-01');
-- E3. data no futuro e sem data: continua ativo
SELECT pg_temp.expect('E3.futuro',  pg_temp.c('ad_id', 'v201', 't201-a2', 'effective_status'), 'ACTIVE');
SELECT pg_temp.expect('E3.sem-data', pg_temp.c('ad_id', 'v201', 't201-a5', 'effective_status'), 'ACTIVE');
SELECT pg_temp.expect('E3.futuro-sem-data-de-fim', pg_temp.c('ad_id', 'v201', 't201-a2', 'ended_at'), '<nulo>');
-- E4. pausado continua pausado, sem data de encerramento
SELECT pg_temp.expect('E4.pausado', pg_temp.c('ad_id', 'v201', 't201-a3', 'effective_status'), 'PAUSED');
SELECT pg_temp.expect('E4.sem-data', pg_temp.c('ad_id', 'v201', 't201-a3', 'ended_at'), '<nulo>');

-- E5. criativo: 5 anúncios, 4 "ativos" na Meta, 2 encerrados (a1, a4), 2 rodando
SELECT pg_temp.expect('E5.ativos',     pg_temp.c('ad_name', 'v201', 'Peça', 'active_count'), '2');
SELECT pg_temp.expect('E5.encerrados', pg_temp.c('ad_name', 'v201', 'Peça', 'ended_count'), '2');
SELECT pg_temp.expect('E5.data-mais-recente', left(pg_temp.c('ad_name', 'v201', 'Peça', 'ended_at'), 10), '2026-11-09');
SELECT pg_temp.expect('E5.pausados-intactos', pg_temp.c('ad_name', 'v201', 'Peça', 'paused_self_count'), '1');
SELECT pg_temp.expect('E5.v184-contava-4', pg_temp.c('ad_name', 'v184', 'Peça', 'active_count'), '4');

-- E6. abas de conjunto e de campanha
SELECT pg_temp.expect('E6.conjunto-vencido',  pg_temp.c('adset_id', 'v201', 's-venc', 'effective_status'), 'ENDED');
SELECT pg_temp.expect('E6.conjunto-data',     left(pg_temp.c('adset_id', 'v201', 's-venc', 'ended_at'), 10), '2026-11-09');
SELECT pg_temp.expect('E6.conjunto-futuro',   pg_temp.c('adset_id', 'v201', 's-fut', 'effective_status'), 'ACTIVE');
SELECT pg_temp.expect('E6.conjunto-de-campanha-vencida', pg_temp.c('adset_id', 'v201', 's-c2', 'effective_status'), 'ENDED');
SELECT pg_temp.expect('E6.campanha-vencida',  pg_temp.c('campaign_id', 'v201', 'c2', 'effective_status'), 'ENDED');
SELECT pg_temp.expect('E6.campanha-sem-data', pg_temp.c('campaign_id', 'v201', 'c1', 'effective_status'), 'ACTIVE');
SELECT pg_temp.expect('E6.v184-conjunto-ativo', pg_temp.c('adset_id', 'v184', 's-venc', 'effective_status'), 'ACTIVE');

DO $$ BEGIN RAISE NOTICE 'OK: 201 — conjunto encerrado, 22 checagens'; END $$;

ROLLBACK;
