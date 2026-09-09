-- Teste da 149: nenhuma rotina de public e executavel por um papel sem GRANT,
-- e os papeis do app continuam executando exatamente o que executavam.
--
-- Pre-requisito: laboratorio restaurado COM owners e ACLs do dump atual
-- (pg_restore SEM --no-owner/--no-acl) — sem isso nao ha privilegio para testar.
-- Rodar como superusuario do lab (hookify_lab); o teste troca de papel por dentro.
--
-- Sabotagens que TEM de fazer este teste falhar:
--   1. Rodar ANTES de aplicar a 149                          -> falha em A1
--   2. Aplicar 147_rollback.sql                              -> falha em A1 e D1
--   3. Tirar o ALTER DEFAULT PRIVILEGES da migration         -> falha em C1
\set ON_ERROR_STOP on
\timing off
BEGIN;

CREATE FUNCTION pg_temp.expect(rotulo text, obtido text, esperado text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF obtido IS DISTINCT FROM esperado THEN
    RAISE EXCEPTION 'FALHOU %: obtido=% esperado=%', rotulo, obtido, esperado;
  END IF;
END $$;

-- Usuario real com mais packs, e ate 3 packs dele sem conflito entre si
-- (a v145 recusa selecao sobreposta) — o primeiro pack basta para o smoke.
CREATE TEMP TABLE t_user AS
SELECT user_id, (array_agg(id ORDER BY date_stop DESC))[1:1] AS pack_ids,
       min(date_start) AS date_start, max(date_stop) AS date_stop
FROM public.packs
WHERE user_id = (SELECT user_id FROM public.packs GROUP BY 1 ORDER BY count(*) DESC LIMIT 1)
GROUP BY user_id;
GRANT SELECT ON t_user TO PUBLIC;   -- os papeis do app leem o setup do teste

-- Papel novo, sem nenhum GRANT: e o que o sandbox do chat (ou um BI) seria.
CREATE ROLE lab_probe_147 NOLOGIN;

-- ---------------------------------------------------------------------------
-- A. Papel sem GRANT nao executa RPC nem le tabela de public
-- ---------------------------------------------------------------------------
SET ROLE lab_probe_147;

-- A RPC do Manager e testada por has_function_privilege (A0), nao por chamada:
-- o "Forbidden" dela tambem usa 42501, e mascararia a diferenca. A chamada de
-- verdade (A1) usa purge_pack_action_log, que nao se auto-verifica: antes da 149
-- o papel sem grant a executa; depois, 42501.
CREATE TEMP TABLE t_a AS SELECT 'nao rodou'::text AS rpc, 'nao rodou'::text AS tabela, 'nao rodou'::text AS acesso;
DO $$
BEGIN
  BEGIN
    PERFORM public.purge_pack_action_log();
    UPDATE t_a SET rpc = 'executou';
  EXCEPTION WHEN insufficient_privilege THEN UPDATE t_a SET rpc = SQLSTATE;
  END;
  BEGIN
    PERFORM count(*) FROM public.ads;
    UPDATE t_a SET tabela = 'leu';
  EXCEPTION WHEN insufficient_privilege THEN UPDATE t_a SET tabela = SQLSTATE;
  END;
  BEGIN
    PERFORM public.resolve_pack_access(ARRAY[]::uuid[], '00000000-0000-4000-8000-0000000000aa'::uuid);
    UPDATE t_a SET acesso = 'executou';
  EXCEPTION WHEN insufficient_privilege THEN UPDATE t_a SET acesso = SQLSTATE;
  END;
END $$;

RESET ROLE;
SELECT pg_temp.expect('A0 papel sem grant nao tem EXECUTE nas 12 rotinas antes abertas',
  (SELECT count(*)::text FROM pg_proc p
   WHERE p.pronamespace = 'public'::regnamespace
     AND p.proname IN ('ad_performance_rollup_rebuild', 'ad_performance_rollup_sync_ins',
       'ad_performance_rollup_sync_upd', 'fetch_entity_performance_v145',
       'fetch_manager_performance_base_v145', 'fetch_manager_performance_series_v145',
       'fetch_manager_rankings_core_v2', 'fetch_manager_rankings_retention_v2',
       'fetch_manager_rankings_series_v2', 'handle_new_user_subscription',
       'purge_pack_action_log', 'set_subscriptions_updated_at')
     AND has_function_privilege('lab_probe_147', p.oid, 'execute')),
  '0');
SELECT pg_temp.expect('A1 chamada de rotina antes aberta negada ao papel sem grant', (SELECT rpc FROM t_a), '42501');
SELECT pg_temp.expect('A2 tabela de public negada ao papel sem grant', (SELECT tabela FROM t_a), '42501');
SELECT pg_temp.expect('A3 resolve_pack_access negada ao papel sem grant', (SELECT acesso FROM t_a), '42501');

-- ---------------------------------------------------------------------------
-- B. Papeis do app continuam executando (smoke das RPCs que o app chama)
-- ---------------------------------------------------------------------------
SET ROLE authenticated;
SELECT set_config('request.jwt.claims',
  json_build_object('sub', (SELECT user_id FROM t_user), 'role', 'authenticated')::text, true);

SELECT pg_temp.expect('B1 authenticated executa fetch_manager_performance_base_v145',
  (SELECT jsonb_typeof(public.fetch_manager_performance_base_v145(
      u.user_id, u.date_start, u.date_stop, 'ad_name', u.pack_ids,
      NULL, NULL, NULL, NULL, NULL, true, true, 5, 0, 'spend', NULL, false))
   FROM t_user u),
  'object');

SELECT pg_temp.expect('B2 authenticated executa fetch_entity_performance_v145',
  (SELECT CASE WHEN public.fetch_entity_performance_v145(
      u.user_id, u.date_start, u.date_stop, 'ad_name', 'lab-nome-inexistente', u.pack_ids) IS NOT NULL
        THEN 'ok' ELSE 'nulo' END FROM t_user u),
  'ok');

RESET ROLE;
SET ROLE service_role;

SELECT pg_temp.expect('B3 service_role executa resolve_pack_access',
  (SELECT count(*)::text FROM t_user u, public.resolve_pack_access(u.pack_ids, u.user_id)),
  '1');

SELECT pg_temp.expect('B4 service_role executa detect_pack_conflicts',
  (SELECT CASE WHEN (SELECT count(*) FROM t_user u, public.detect_pack_conflicts(u.pack_ids, u.user_id)) >= 0
        THEN 'ok' END),
  'ok');

SELECT pg_temp.expect('B5 service_role executa resolve_pack_mql_leadscore_min',
  (SELECT CASE WHEN (SELECT public.resolve_pack_mql_leadscore_min(u.user_id, u.pack_ids) FROM t_user u) IS NULL
        THEN 'ok' ELSE 'ok' END),
  'ok');

RESET ROLE;

SELECT pg_temp.expect('B6 anon mantem EXECUTE explicito na RPC do Manager',
  (SELECT has_function_privilege('anon', p.oid, 'execute')::text
   FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
     AND p.proname = 'fetch_manager_performance_base_v145'),
  'true');

-- ---------------------------------------------------------------------------
-- C. Funcao NOVA criada pelo postgres nasce fechada a PUBLIC e aberta ao app
-- ---------------------------------------------------------------------------
SET ROLE postgres;
CREATE FUNCTION public.lab_147_nova() RETURNS integer LANGUAGE sql AS 'SELECT 1';
RESET ROLE;

SELECT pg_temp.expect('C1 funcao nova: papel sem grant nao executa',
  has_function_privilege('lab_probe_147', 'public.lab_147_nova()', 'execute')::text, 'false');
SELECT pg_temp.expect('C2 funcao nova: authenticated executa (default privileges)',
  has_function_privilege('authenticated', 'public.lab_147_nova()', 'execute')::text, 'true');
SELECT pg_temp.expect('C3 funcao nova: service_role executa (default privileges)',
  has_function_privilege('service_role', 'public.lab_147_nova()', 'execute')::text, 'true');

-- ---------------------------------------------------------------------------
-- D. Nenhuma rotina de public executavel por PUBLIC
-- ---------------------------------------------------------------------------
SELECT pg_temp.expect('D1 zero rotinas de public executaveis por PUBLIC',
  (SELECT count(*)::text FROM pg_proc p
   WHERE p.pronamespace = 'public'::regnamespace
     AND has_function_privilege('public', p.oid, 'execute')),
  '0');

DO $$ BEGIN RAISE NOTICE 'OK: 14 assercoes'; END $$;
ROLLBACK;
