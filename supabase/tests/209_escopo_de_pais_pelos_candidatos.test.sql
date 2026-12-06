-- Teste da 209: `parent_entities_in_scope` tem de devolver, para os candidatos, EXATAMENTE
-- o que o backend montava com `present_parent_ids` (151) + o SELECT de `parent_entities`
-- em lotes de 200 — nos casos de borda e em toda conta de todo silo do laboratório.
--
-- ORDEM DE PROPÓSITO (como na 151): bordas (B) antes do diferencial (A), para cada borda
-- ser vista falhando pela sabotagem que lhe corresponde.
--
-- Sabotagens que TÊM de fazer este teste falhar (rodadas em 06/12, cada uma vista falhando):
--   1. tirar `a.user_id = p_user_id` da sonda de campanha ....... falha em B1.campanha
--   2. tirar `a.user_id = p_user_id` da sonda de conjunto ....... falha em B1.conjunto
--   3. tirar `pe.user_id = p_user_id` do join .................. falha em B2
--   4. `join` no lugar de `left join` ........................... falha em B3
--   5. tirar o `coalesce(..., '{}')` ............................ falha em B6
--   6. SECURITY DEFINER no lugar de INVOKER ..................... falha em B7
--   7. `limit 1000` dentro de `escopo` .......................... falha em B5
--   8. `end_time` fora do objeto ................................ falha em B4
-- O diferencial (A) fica por último como rede: cobre os silos reais e os sintéticos daqui.
\set ON_ERROR_STOP on
\timing off
BEGIN;
-- O PostgREST do Supabase roda em UTC; o laboratório, em America/Sao_Paulo. A grafia da
-- data muda com o fuso (o instante não — o backend compara instantes).
SET LOCAL timezone = 'UTC';

CREATE FUNCTION pg_temp.expect(rotulo text, obtido text, esperado text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF obtido IS DISTINCT FROM esperado THEN
    RAISE EXCEPTION 'FALHOU %: obtido=% esperado=%', rotulo, obtido, esperado;
  END IF;
END $$;

\set u_a    '''00000000-0000-4000-8000-000000000209'''
\set u_b    '''00000000-0000-4000-8000-00000000020a'''
\set u_mil  '''00000000-0000-4000-8000-00000000020b'''

-- u_a: campanha c-a/conjunto s-a com anúncio e linha de pai; c-nova/s-nova com anúncio e SEM
-- linha de pai (pai novo); c-b só existe em u_b; c-dividida tem anúncio nos dois silos
-- (conta Meta conectada por dois usuários — existe em produção) e linha de pai só em u_b.
INSERT INTO public.ads (ad_id, user_id, campaign_id, adset_id) VALUES
  ('t209-a1', :u_a::uuid, 'c-a', 's-a'),
  ('t209-a2', :u_a::uuid, 'c-nova', 's-nova'),
  ('t209-a3', :u_a::uuid, 'c-dividida', 's-dividido'),
  ('t209-a4', :u_a::uuid, NULL, NULL),
  ('t209-b1', :u_b::uuid, 'c-b', 's-b'),
  ('t209-b2', :u_b::uuid, 'c-dividida', 's-dividido');

INSERT INTO public.parent_entities (user_id, entity_id, level, account_id, campaign_id,
                                    daily_budget, lifetime_budget, budget_mode, effective_status, end_time) VALUES
  (:u_a::uuid, 'c-a', 'campaign', 'act_1', NULL, 1000, NULL, 'cbo', 'ACTIVE', NULL),
  (:u_a::uuid, 's-a', 'adset', 'act_1', 'c-a', NULL, 5000, NULL, 'PAUSED', '2026-11-09 23:00:00+00'),
  (:u_b::uuid, 'c-dividida', 'campaign', 'act_9', NULL, 777, NULL, 'cbo', 'ACTIVE', NULL),
  (:u_b::uuid, 's-dividido', 'adset', 'act_9', 'c-dividida', 888, NULL, NULL, 'ACTIVE', NULL);

INSERT INTO public.ads (ad_id, user_id, campaign_id, adset_id)
SELECT 't209-m-' || i, :u_mil::uuid, 'cm-' || lpad(i::text, 5, '0'), 'sm-' || lpad(i::text, 5, '0')
FROM generate_series(1, 1200) i;

-- B6 e B3 PRIMEIRO: as sabotagens deles (sem coalesce; join interno) também quebrariam
-- B1/B2, que então seriam vistas falhando no lugar delas e B6/B3 ficariam sem prova.
-- B6: nada no escopo = objeto vazio, nunca NULL (o backend testa pertencimento nele).
SELECT pg_temp.expect('B6.vazio-nao-e-null',
  (SELECT public.parent_entities_in_scope(:u_a::uuid, ARRAY['nao-existe'], ARRAY[]::text[]))::text, '{}');
SELECT pg_temp.expect('B6.listas-vazias',
  (SELECT public.parent_entities_in_scope(:u_a::uuid, ARRAY[]::text[], ARRAY[]::text[]))::text, '{}');

-- B3: pai presente SEM linha em parent_entities volta com null — é o "pai novo" que o
-- backend tem de inserir. Sumir com ele deixaria o pai sem status e sem orçamento.
SELECT pg_temp.expect('B3.pai-novo-volta-null',
  (SELECT public.parent_entities_in_scope(:u_a::uuid, ARRAY['c-nova'], ARRAY['s-nova']))::text,
  '{"c-nova": null, "s-nova": null}');

-- B1: candidato que só tem anúncio no silo vizinho não entra.
SELECT pg_temp.expect('B1.campanha',
  (SELECT public.parent_entities_in_scope(:u_a::uuid, ARRAY['c-b'], ARRAY[]::text[]))::text, '{}');
SELECT pg_temp.expect('B1.conjunto',
  (SELECT public.parent_entities_in_scope(:u_a::uuid, ARRAY[]::text[], ARRAY['s-b']))::text, '{}');

-- B2: campanha presente nos dois silos, linha de pai só no vizinho: o silo vê null, não a
-- linha do vizinho (os valores dele vazariam e o pai nunca seria gravado no silo certo).
SELECT pg_temp.expect('B2.linha-do-vizinho-nao-vaza',
  (SELECT public.parent_entities_in_scope(:u_a::uuid, ARRAY['c-dividida'], ARRAY['s-dividido']))::text,
  '{"c-dividida": null, "s-dividido": null}');

-- B4: linha existente volta com os campos que o backend compara, nos tipos do PostgREST
-- (orçamento número, data ISO). Objeto inteiro, não campo a campo.
SELECT pg_temp.expect('B4.linha-existente',
  (SELECT public.parent_entities_in_scope(:u_a::uuid, ARRAY['c-a'], ARRAY['s-a'])
     = jsonb_build_object(
         'c-a', jsonb_build_object('level','campaign','account_id','act_1','campaign_id',null,
                  'daily_budget',1000,'lifetime_budget',null,'budget_mode','cbo',
                  'effective_status','ACTIVE','end_time',null),
         's-a', jsonb_build_object('level','adset','account_id','act_1','campaign_id','c-a',
                  'daily_budget',null,'lifetime_budget',5000,'budget_mode',null,
                  'effective_status','PAUSED','end_time','2026-11-09T23:00:00+00:00')))::text,
  'true');

-- B5: 1.200 + 1.200 pais voltam todos — um valor jsonb, sem o teto de 1.000 linhas.
SELECT pg_temp.expect('B5.mil-e-duzentos-de-cada',
  (SELECT count(*)::text FROM jsonb_object_keys(public.parent_entities_in_scope(:u_mil::uuid,
     (SELECT array_agg('cm-' || lpad(i::text, 5, '0')) FROM generate_series(1, 1200) i),
     (SELECT array_agg('sm-' || lpad(i::text, 5, '0')) FROM generate_series(1, 1200) i)))),
  '2400');

-- B7: com o JWT de u_b, pedir o silo de u_a devolve vazio (RLS de `ads`); pedir o próprio, o dele.
-- (o papel authenticated não executa pg_temp.expect: o valor sai por \gset e é conferido depois)
SELECT set_config('request.jwt.claims', json_build_object('sub', :u_b, 'role', 'authenticated')::text, true);
SET LOCAL ROLE authenticated;
SELECT public.parent_entities_in_scope(:u_a::uuid, ARRAY['c-a', 'c-nova'], ARRAY['s-a'])::text AS b7_alheio,
       public.parent_entities_in_scope(:u_b::uuid, ARRAY['c-b', 'c-dividida'], ARRAY[]::text[])
         -> 'c-dividida' ->> 'daily_budget' AS b7_proprio \gset
RESET ROLE;
SELECT pg_temp.expect('B7.rls-silo-alheio', :'b7_alheio', '{}');
SELECT pg_temp.expect('B7.rls-silo-proprio', :'b7_proprio', '777');

-- B8: NULL, vazio e repetido na entrada não quebram nem duplicam.
SELECT pg_temp.expect('B8.entrada-suja',
  (SELECT public.parent_entities_in_scope(:u_a::uuid, ARRAY[NULL, '', 'c-nova', 'c-nova'], ARRAY[NULL]::text[]))::text,
  '{"c-nova": null}');

-- ===========================================================================
-- A. DIFERENCIAL CONTRA O CAMINHO ANTIGO — toda conta de todo silo, real e sintético
--
-- Antigo, em Python: escopo = present_parent_ids(u); candidato entra se está no escopo;
-- linha atual = SELECT dos campos de comparação em parent_entities por (u, entity_id).
-- Candidatos por conta: os pais conhecidos da conta + os pais dos anúncios dela + 50 ids
-- que não existem + até 200 pais de anúncios de OUTROS silos (o edge de uma conta
-- conectada por dois usuários traz pais que só existem no vizinho).
-- ===========================================================================
CREATE TEMP TABLE t_cand AS
WITH contas AS (SELECT DISTINCT user_id, coalesce(account_id, '') AS acc FROM public.ads)
SELECT k.user_id, k.acc,
  (SELECT coalesce(array_agg(DISTINCT x), '{}') FROM (
     SELECT pe.entity_id x FROM public.parent_entities pe
       WHERE pe.user_id = k.user_id AND coalesce(pe.account_id, '') = k.acc AND pe.level = 'campaign'
     UNION SELECT a.campaign_id FROM public.ads a
       WHERE a.user_id = k.user_id AND coalesce(a.account_id, '') = k.acc AND a.campaign_id IS NOT NULL
     UNION SELECT 'falsa-c-' || g FROM generate_series(1, 50) g
     UNION (SELECT a.campaign_id FROM public.ads a
       WHERE a.user_id <> k.user_id AND a.campaign_id IS NOT NULL LIMIT 200)) t) AS c,
  (SELECT coalesce(array_agg(DISTINCT x), '{}') FROM (
     SELECT pe.entity_id x FROM public.parent_entities pe
       WHERE pe.user_id = k.user_id AND coalesce(pe.account_id, '') = k.acc AND pe.level = 'adset'
     UNION SELECT a.adset_id FROM public.ads a
       WHERE a.user_id = k.user_id AND coalesce(a.account_id, '') = k.acc AND a.adset_id IS NOT NULL
     UNION SELECT 'falsa-s-' || g FROM generate_series(1, 50) g
     UNION (SELECT a.adset_id FROM public.ads a
       WHERE a.user_id <> k.user_id AND a.adset_id IS NOT NULL LIMIT 200)) t) AS s
FROM contas k;

CREATE TEMP TABLE t_dif AS
SELECT t.user_id, t.acc,
  (SELECT coalesce(jsonb_object_agg(x.id, CASE WHEN pe.entity_id IS NULL THEN NULL ELSE jsonb_build_object(
            'level', pe.level, 'account_id', pe.account_id, 'campaign_id', pe.campaign_id,
            'daily_budget', pe.daily_budget, 'lifetime_budget', pe.lifetime_budget,
            'budget_mode', pe.budget_mode, 'effective_status', pe.effective_status,
            'end_time', pe.end_time) END), '{}'::jsonb)
   FROM (SELECT DISTINCT id FROM (
           SELECT unnest(t.c) id INTERSECT SELECT unnest(p.campaign_ids)
           UNION
           SELECT unnest(t.s) INTERSECT SELECT unnest(p.adset_ids)) q) x
   LEFT JOIN public.parent_entities pe ON pe.user_id = t.user_id AND pe.entity_id = x.id) AS antigo,
  public.parent_entities_in_scope(t.user_id, t.c, t.s) AS novo
FROM t_cand t
CROSS JOIN LATERAL public.present_parent_ids(t.user_id) p;

SELECT pg_temp.expect('A.contas-com-divergencia',
  (SELECT count(*)::text FROM t_dif WHERE antigo IS DISTINCT FROM novo), '0');

-- Guardas contra o teste vazio ou trivial.
SELECT pg_temp.expect('A.tem-conta-para-comparar',
  (SELECT (count(*) >= 10)::text FROM t_dif), 'true');
SELECT pg_temp.expect('A.tem-pai-existente-e-pai-novo',
  (SELECT (sum((SELECT count(*) FROM jsonb_each(novo) e WHERE e.value <> 'null'::jsonb)) > 1000
       AND sum((SELECT count(*) FROM jsonb_each(novo) e WHERE e.value = 'null'::jsonb)) >= 1)::text
   FROM t_dif), 'true');

SELECT '209 OK — ' || (SELECT count(*) FROM t_dif) || ' contas, '
       || (SELECT sum((SELECT count(*) FROM jsonb_object_keys(novo))) FROM t_dif) || ' pais no escopo' AS resultado;

ROLLBACK;
