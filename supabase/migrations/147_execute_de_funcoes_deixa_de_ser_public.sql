-- ===========================================================================
-- 147. EXECUTE das funcoes de public deixa de pertencer a PUBLIC.
--
-- O Postgres concede EXECUTE a PUBLIC em toda funcao nova por default. As
-- migrations do projeto revogaram isso em 16 das 37 funcoes de public (as de
-- e-mail, de acesso a pack, de lease de job) e deixaram 21 abertas: 9
-- auxiliares (derive_*, parse_value, triggers de updated_at) e 12 SECURITY
-- DEFINER — entre elas fetch_manager_performance_base_v145,
-- fetch_entity_performance_v145, fetch_manager_rankings_core_v2 e
-- ad_performance_rollup_rebuild, todas com p_user_id livre. Hoje nao ha papel no banco alem dos do
-- Supabase, entao o furo e latente: o PRIMEIRO papel novo (o sandbox do chat, um
-- BI, uma replica logica) chamaria a RPC do Manager com o user_id de qualquer
-- pessoa. Medido em producao em 2026-09-08: 12 funcoes com
-- has_function_privilege('public', f, 'execute') = true.
--
-- O que muda: PUBLIC perde EXECUTE em todas as rotinas de public (existentes e,
-- pelos default privileges do papel postgres, as futuras). Os papeis do app
-- (anon, authenticated, service_role) mantem o que USAM: cada rotina que o app
-- chama tem GRANT explicito para o papel que a chama (herdado dos ALTER DEFAULT
-- PRIVILEGES do projeto). A migration prova isso antes de commitar: tira um
-- retrato de quem-executa-o-que para os tres papeis, revoga, e aborta se o
-- conjunto de pares perdidos for diferente da lista abaixo — que e o que o
-- laboratorio revelou em 2026-09-08 e que foi conferido par a par:
--   anon          -> fetch_manager_rankings_retention_v2, fetch_manager_rankings_series_v2
--                    (o backend chama com o JWT do usuario ou service_role; nunca anon;
--                    o frontend nao chama .rpc() direto)
--   anon          -> handle_new_user_subscription, set_subscriptions_updated_at
--                    (funcoes de trigger: EXECUTE so e checado no CREATE TRIGGER)
--   anon, authenticated -> purge_pack_action_log (job do pg_cron, roda como postgres)
-- Qualquer outro par perdido aborta a migration.
--
-- O que NAO muda: USAGE no schema public continua com PUBLIC. Onze papeis
-- internos do Supabase (storage, auth, realtime, read_only, dashboard...) so
-- tem USAGE por essa via, e a lista deles muda com upgrades da plataforma.
-- Sem GRANT em tabela nem em funcao, USAGE sozinho expoe apenas nomes de
-- objetos — o furo real era o EXECUTE. Desvio consciente da condicao #6 da
-- revisao de restricoes do Chat Analista (chat-analista-design.md, 8.2).
--
-- Rollback: 147_rollback.sql (devolve EXECUTE a PUBLIC nas rotinas e nos
-- default privileges). Aplicar em producao fora de horario, depois de o teste
-- 147 passar no laboratorio restaurado COM owners e ACLs do dump atual.
-- ===========================================================================
BEGIN;

-- Retrato: para cada rotina de public e cada papel do app, pode executar?
CREATE TEMP TABLE _acl_147 ON COMMIT DROP AS
SELECT p.oid AS fn, r.rolname, has_function_privilege(r.rolname, p.oid, 'execute') AS ok
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
CROSS JOIN (VALUES ('anon'), ('authenticated'), ('service_role')) r(rolname)
WHERE n.nspname = 'public';

REVOKE EXECUTE ON ALL ROUTINES IN SCHEMA public FROM PUBLIC;

-- GLOBAL, sem "IN SCHEMA": privilegio default por schema e SOMADO ao global,
-- nunca subtraido — o projeto ja tinha um REVOKE por schema (o defacl de
-- public aparece sem PUBLIC) e mesmo assim toda funcao nova nascia com
-- "=X/postgres". So o revoke global tira o EXECUTE de PUBLIC do built-in.
-- Vale para funcoes criadas pelo papel postgres (psql e SQL editor do
-- Supabase rodam como postgres) em qualquer schema, inclusive o futuro "chat".
ALTER DEFAULT PRIVILEGES FOR ROLE postgres REVOKE EXECUTE ON ROUTINES FROM PUBLIC;

-- Prova 1: os pares (papel do app, rotina) perdidos sao EXATAMENTE os esperados.
DO $$
DECLARE
  v_perdidos text[];
  v_esperados text[] := ARRAY[
    'anon -> fetch_manager_rankings_retention_v2',
    'anon -> fetch_manager_rankings_series_v2',
    'anon -> handle_new_user_subscription',
    'anon -> set_subscriptions_updated_at',
    'anon -> purge_pack_action_log',
    'authenticated -> purge_pack_action_log'
  ];
  v_inesperados text[];
BEGIN
  SELECT coalesce(array_agg(a.rolname || ' -> ' || p.proname ORDER BY 1), '{}')
    INTO v_perdidos
  FROM _acl_147 a
  JOIN pg_proc p ON p.oid = a.fn
  WHERE a.ok IS DISTINCT FROM has_function_privilege(a.rolname, a.fn, 'execute');

  SELECT coalesce(array_agg(x), '{}') INTO v_inesperados
  FROM unnest(v_perdidos) x WHERE x <> ALL (v_esperados);
  IF array_length(v_inesperados, 1) > 0 THEN
    RAISE EXCEPTION '147 abortada: papel do app perderia EXECUTE fora da lista esperada: %',
      array_to_string(v_inesperados, ', ');
  END IF;
  -- Ganho nunca e esperado: revogar de PUBLIC nao pode dar acesso a ninguem.
  IF EXISTS (SELECT 1 FROM _acl_147 a WHERE NOT a.ok AND has_function_privilege(a.rolname, a.fn, 'execute')) THEN
    RAISE EXCEPTION '147 abortada: um papel do app GANHOU EXECUTE — impossivel, investigar';
  END IF;
  RAISE NOTICE '147: pares perdidos (todos esperados): %', array_to_string(v_perdidos, ', ');
END $$;

-- Prova 2: PUBLIC nao executa mais nada em public.
DO $$
DECLARE v_abertas text;
BEGIN
  SELECT string_agg(p.oid::regprocedure::text, ', ')
    INTO v_abertas
  FROM pg_proc p
  JOIN pg_namespace n ON n.oid = p.pronamespace
  WHERE n.nspname = 'public'
    AND has_function_privilege('public', p.oid, 'execute');
  IF v_abertas IS NOT NULL THEN
    RAISE EXCEPTION '147 abortada: ainda executavel por PUBLIC: %', v_abertas;
  END IF;
END $$;

-- Prova 3: funcao NOVA criada pelo postgres nasce sem PUBLIC e com os papeis
-- do app (o default por schema continua concedendo anon/authenticated/service_role).
CREATE FUNCTION public._prova_147() RETURNS integer LANGUAGE sql AS 'SELECT 1';
DO $$
BEGIN
  IF has_function_privilege('public', 'public._prova_147()', 'execute') THEN
    RAISE EXCEPTION '147 abortada: funcao nova ainda nasce executavel por PUBLIC (revoke default nao pegou)';
  END IF;
  IF NOT (has_function_privilege('authenticated', 'public._prova_147()', 'execute')
          AND has_function_privilege('service_role', 'public._prova_147()', 'execute')
          AND has_function_privilege('anon', 'public._prova_147()', 'execute')) THEN
    RAISE EXCEPTION '147 abortada: funcao nova perdeu o default dos papeis do app';
  END IF;
END $$;
DROP FUNCTION public._prova_147();

COMMIT;
