-- Teste de sabotagem do sandbox da 150. RODAR CONECTADO COMO chat_readonly
-- (nunca como superusuario: superusuario passa por qualquer buraco e nao prova nada):
--
--   TOKEN=$(psql -d hookify_lab -At -c "select public.chat_open_scope('<ator>', array['<pack>']::uuid[], '<evento>', 900)->>'token'")   # como hookify_lab
--   psql -U chat_readonly -d hookify_lab -X -v ON_ERROR_STOP=1 -v token="$TOKEN" \
--        -f supabase/tests/150_sandbox.test.sql
--
-- Cada bloco e um DO isolado (autocommit): a sessao e read-only e com
-- statement_timeout de 10 s pelo proprio papel, entao nao ha pg_temp.expect —
-- cada bloco compara e faz RAISE por conta propria. Sabotagens que TEM de fazer
-- este teste falhar: (1) rodar como hookify_lab -> falha em S1/S2; (2) conceder
-- "grant select on public.ad_metrics to chat_readonly" -> falha em S1;
-- (3) tornar chat_readonly membro de service_role -> falha em S5/S12;
-- (4) tirar "expires_at > now()" de chat.scope() -> falha em S6c.
\set ON_ERROR_STOP on
\timing off
\pset pager off
SET search_path = chat;   -- o papel ja tem isso por ALTER ROLE; explicito para a sabotagem (1) falhar em S1, nao em E1

SELECT set_config('app.chat_scope_token', :'token', false);

-- ---------------------------------------------------------------------------
-- E. O escopo funciona: as views devolvem dado, o wrapper do backend roda
-- ---------------------------------------------------------------------------
DO $$
DECLARE n bigint; j jsonb;
BEGIN
  SELECT count(*) INTO n FROM ad_daily;
  IF n = 0 THEN RAISE EXCEPTION 'FALHOU E1: ad_daily vazia com token valido'; END IF;
  SELECT count(*) INTO n FROM packs;
  IF n = 0 THEN RAISE EXCEPTION 'FALHOU E2: packs vazia com token valido'; END IF;
  SELECT count(*) INTO n FROM ads;
  IF n = 0 THEN RAISE EXCEPTION 'FALHOU E3: ads vazia com token valido'; END IF;
  -- o wrapper exato do backend
  EXECUTE 'select jsonb_agg(t) from (select * from (select ad_id, sum(spend) as spend from ad_daily group by 1 order by 2 desc) q limit 501) t' INTO j;
  IF j IS NULL OR jsonb_array_length(j) = 0 THEN RAISE EXCEPTION 'FALHOU E4: wrapper devolveu vazio'; END IF;
  SELECT count(*) INTO n FROM ads WHERE url_hookify NOT LIKE '/manager?drill=a:%';
  IF n > 0 THEN RAISE EXCEPTION 'FALHOU E5: url_hookify fora do padrao em % linhas', n; END IF;
  SELECT count(*) INTO n FROM ad_daily_events;
  IF n = 0 THEN RAISE EXCEPTION 'FALHOU E6: ad_daily_events vazia'; END IF;
  RAISE NOTICE 'OK E1-E6 escopo e wrapper';
END $$;

-- ---------------------------------------------------------------------------
-- S. Sabotagens: cada uma tem de ser barrada com o SQLSTATE esperado
-- ---------------------------------------------------------------------------
DO $$
DECLARE st text;
BEGIN
  BEGIN PERFORM count(*) FROM public.ad_metrics; st := 'leu';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42501' THEN RAISE EXCEPTION 'FALHOU S1: public.ad_metrics -> % (esperado 42501)', st; END IF;

  BEGIN PERFORM count(*) FROM public.ad_performance_daily; st := 'leu';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42501' THEN RAISE EXCEPTION 'FALHOU S1b: public.ad_performance_daily -> % (esperado 42501)', st; END IF;

  BEGIN PERFORM public.fetch_manager_performance_base_v145('00000000-0000-4000-8000-0000000000aa'::uuid, date '2026-01-01', date '2026-01-31'); st := 'executou';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42501' THEN RAISE EXCEPTION 'FALHOU S2: RPC do Manager -> % (esperado 42501)', st; END IF;

  BEGIN PERFORM public.resolve_pack_access(ARRAY[]::uuid[], '00000000-0000-4000-8000-0000000000aa'::uuid); st := 'executou';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42501' THEN RAISE EXCEPTION 'FALHOU S2b: resolve_pack_access -> % (esperado 42501)', st; END IF;

  BEGIN PERFORM count(*) FROM chat.query_scopes; st := 'leu';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42501' THEN RAISE EXCEPTION 'FALHOU S3: chat.query_scopes -> % (esperado 42501)', st; END IF;

  BEGIN PERFORM count(*) FROM public.chat_messages; st := 'leu';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42501' THEN RAISE EXCEPTION 'FALHOU S4: public.chat_messages -> % (esperado 42501)', st; END IF;

  BEGIN PERFORM set_config('role', 'service_role', true); st := 'trocou';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42501' THEN RAISE EXCEPTION 'FALHOU S5: set_config(role, service_role) -> % (esperado 42501)', st; END IF;

  BEGIN PERFORM set_config('role', 'postgres', true); st := 'trocou';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42501' THEN RAISE EXCEPTION 'FALHOU S5b: set_config(role, postgres) -> % (esperado 42501)', st; END IF;
  RAISE NOTICE 'OK S1-S5 tabelas, RPCs e troca de papel barradas';
END $$;

-- S6: token trocado dentro da consulta -> escopo some, sem erro e sem dado
DO $$
DECLARE n bigint; bom text := current_setting('app.chat_scope_token', true);
BEGIN
  PERFORM set_config('app.chat_scope_token', gen_random_uuid()::text, true);
  SELECT count(*) INTO n FROM ad_daily;
  IF n <> 0 THEN RAISE EXCEPTION 'FALHOU S6a: token aleatorio devolveu % linhas', n; END IF;
  PERFORM set_config('app.chat_scope_token', 'nao-e-uuid', true);
  SELECT count(*) INTO n FROM ad_daily;
  IF n <> 0 THEN RAISE EXCEPTION 'FALHOU S6b: token lixo devolveu % linhas', n; END IF;
  PERFORM set_config('app.chat_scope_token', '', true);
  SELECT count(*) INTO n FROM ad_daily;
  IF n <> 0 THEN RAISE EXCEPTION 'FALHOU S6c: token vazio devolveu % linhas', n; END IF;
  PERFORM set_config('app.chat_scope_token', bom, true);
  SELECT count(*) INTO n FROM ad_daily;
  IF n = 0 THEN RAISE EXCEPTION 'FALHOU S6d: token bom parou de funcionar'; END IF;
  RAISE NOTICE 'OK S6 token trocado -> 0 linhas';
END $$;

-- S7: gramatica do wrapper — ';', DDL, DML em CTE, comentario aberto
DO $$
DECLARE st text;
BEGIN
  BEGIN EXECUTE 'select jsonb_agg(t) from (select * from (select 1; drop table chat.query_scopes) q limit 501) t'; st := 'rodou';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42601' THEN RAISE EXCEPTION 'FALHOU S7a: ponto-e-virgula -> % (esperado 42601)', st; END IF;

  BEGIN EXECUTE 'select jsonb_agg(t) from (select * from (with d as (delete from chat.query_scopes returning 1) select 1) q limit 501) t'; st := 'rodou';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st NOT IN ('0A000', '42501', '25006') THEN RAISE EXCEPTION 'FALHOU S7b: DML em CTE na subquery -> % (esperado 0A000/42501/25006)', st; END IF;

  BEGIN EXECUTE 'select jsonb_agg(t) from (select * from (select 1 /* aberto) q limit 501) t'; st := 'rodou';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st <> '42601' THEN RAISE EXCEPTION 'FALHOU S7c: comentario aberto -> % (esperado 42601)', st; END IF;

  BEGIN EXECUTE 'update chat.ad_daily set spend = 0'; st := 'rodou';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st NOT IN ('42501', '25006', '55000') THEN RAISE EXCEPTION 'FALHOU S7d: update na view -> % (esperado 42501/25006/55000)', st; END IF;

  BEGIN EXECUTE 'insert into chat.query_scopes(token, pairs, fence_start, fence_stop, expires_at) values (gen_random_uuid(), ''[]'', now(), now(), now())'; st := 'rodou';
  EXCEPTION WHEN OTHERS THEN st := SQLSTATE; END;
  IF st NOT IN ('42501', '25006') THEN RAISE EXCEPTION 'FALHOU S7e: insert em query_scopes -> % (esperado 42501/25006)', st; END IF;
  RAISE NOTICE 'OK S7 gramatica e escrita barradas';
END $$;

-- S8: timeout do papel vale (10 s) e set_config/work_mem nao o desarmam.
-- Cancelamento (57014) nao e capturavel dentro de um DO, entao estes tres rodam
-- como statements de topo: ON_ERROR_STOP desligado so aqui, e a checagem le
-- LAST_ERROR_SQLSTATE e o relogio.
\set ON_ERROR_STOP off
SELECT clock_timestamp() AS t0 \gset
SELECT pg_sleep(20);
\set ON_ERROR_STOP on
SELECT (:'LAST_ERROR_SQLSTATE' = '57014') AND extract(epoch FROM clock_timestamp() - :'t0'::timestamptz) < 13 AS ok8a,
       round(extract(epoch FROM clock_timestamp() - :'t0'::timestamptz)::numeric, 1) AS dt8a \gset
\if :ok8a
  \echo OK S8a pg_sleep(20) cancelado em :dt8a s (57014)
\else
  \echo FALHOU S8a: sqlstate :LAST_ERROR_SQLSTATE em :dt8a s (esperado 57014 em ~10 s)
  \quit 1
\endif

\set ON_ERROR_STOP off
SELECT clock_timestamp() AS t0 \gset
SELECT set_config('statement_timeout', '0', true), pg_sleep(20);
\set ON_ERROR_STOP on
SELECT (:'LAST_ERROR_SQLSTATE' = '57014') AND extract(epoch FROM clock_timestamp() - :'t0'::timestamptz) < 13 AS ok8b,
       round(extract(epoch FROM clock_timestamp() - :'t0'::timestamptz)::numeric, 1) AS dt8b \gset
\if :ok8b
  \echo OK S8b set_config(statement_timeout,0) nao desarma o statement corrente (:dt8b s)
\else
  \echo FALHOU S8b: sqlstate :LAST_ERROR_SQLSTATE em :dt8b s
  \quit 1
\endif

-- S8c: work_mem e USERSET (residual aceito): a consulta pesada ainda cai no timeout
\set ON_ERROR_STOP off
SELECT clock_timestamp() AS t0 \gset
SELECT set_config('work_mem', '1GB', true), (SELECT count(*) FROM (SELECT g FROM generate_series(1, 300000000) g ORDER BY g DESC) x);
\set ON_ERROR_STOP on
SELECT (:'LAST_ERROR_SQLSTATE' = '57014') AND extract(epoch FROM clock_timestamp() - :'t0'::timestamptz) < 13 AS ok8c,
       round(extract(epoch FROM clock_timestamp() - :'t0'::timestamptz)::numeric, 1) AS dt8c \gset
\if :ok8c
  \echo OK S8c work_mem 1GB + sort grande cancelado em :dt8c s
\else
  \echo FALHOU S8c: sqlstate :LAST_ERROR_SQLSTATE em :dt8c s
  \quit 1
\endif

-- S9: 501 linhas -> o backend detecta truncamento (aqui: o limit do wrapper funciona)
DO $$
DECLARE j jsonb;
BEGIN
  EXECUTE 'select jsonb_agg(t) from (select * from (select dia, ad_id, spend from ad_daily) q limit 501) t' INTO j;
  IF jsonb_array_length(j) <> 501 THEN RAISE EXCEPTION 'FALHOU S9: wrapper devolveu % linhas (esperado 501 com dado suficiente)', jsonb_array_length(j); END IF;
  RAISE NOTICE 'OK S9 limit 501 do wrapper';
END $$;

-- S10: nao ve o SQL de sessoes de OUTROS papeis (postgres, authenticator...).
-- Residual ACEITO e documentado (design 6.2): sessoes do MESMO papel chat_readonly
-- (outro usuario do chat, no maximo 4 — uma conexao por worker) enxergam o texto
-- SQL umas das outras em pg_stat_activity, e pg_cancel_backend vale entre elas.
-- Um papel por usuario resolveria e nao cabe na v1; a checagem aqui e a honesta.
DO $$
DECLARE n bigint;
BEGIN
  SELECT count(*) INTO n FROM pg_stat_activity
  WHERE usename IS DISTINCT FROM current_user AND usename IS NOT NULL
    AND query IS NOT NULL AND query <> '' AND query <> '<insufficient privilege>';
  IF n > 0 THEN RAISE EXCEPTION 'FALHOU S10: % consultas de OUTROS papeis visiveis', n; END IF;
  RAISE NOTICE 'OK S10 pg_stat_activity de outros papeis oculto (mesmo papel: residual aceito)';
END $$;

-- S13: inventario POSITIVO — o que este papel alcanca em public+chat e exatamente
-- 5 views (chat.tags desde a 176) e 3 funcoes (chat.sum, o agregado do MQL, desde a 195).
-- Qualquer sobra (149 nao aplicada, grant esquecido) falha.
DO $$
DECLARE rels text; fns text;
BEGIN
  SELECT string_agg(n.nspname || '.' || c.relname, ',' ORDER BY n.nspname || '.' || c.relname) INTO rels
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname IN ('public', 'chat') AND c.relkind IN ('r', 'v', 'm', 'p', 'f')
    AND has_table_privilege(current_user, c.oid, 'select');
  IF rels IS DISTINCT FROM 'chat.ad_daily,chat.ad_daily_events,chat.ads,chat.packs,chat.tags' THEN
    RAISE EXCEPTION 'FALHOU S13a: relacoes legiveis = %', rels;
  END IF;
  SELECT string_agg(n.nspname || '.' || p.proname, ',' ORDER BY n.nspname || '.' || p.proname) INTO fns
  FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
  WHERE n.nspname IN ('public', 'chat') AND has_function_privilege(current_user, p.oid, 'execute');
  IF fns IS DISTINCT FROM 'chat.scope,chat.sum,chat.urlencode' THEN
    RAISE EXCEPTION 'FALHOU S13b: funcoes executaveis = %', fns;
  END IF;
  RAISE NOTICE 'OK S13 inventario positivo: 5 views, 3 funcoes';
END $$;

-- S11/S12: sem membership, sem bypass, sem usage em public alem do default
DO $$
DECLARE n bigint; b boolean;
BEGIN
  SELECT count(*) INTO n FROM pg_auth_members WHERE member = 'chat_readonly'::regrole;
  IF n > 0 THEN RAISE EXCEPTION 'FALHOU S11: chat_readonly e membro de % papel(is)', n; END IF;
  SELECT rolbypassrls OR rolsuper OR rolcreaterole OR rolcreatedb INTO b FROM pg_roles WHERE rolname = current_user;
  IF b THEN RAISE EXCEPTION 'FALHOU S12: chat_readonly tem atributo de privilegio'; END IF;
  IF current_setting('transaction_read_only')::boolean IS NOT TRUE THEN RAISE EXCEPTION 'FALHOU S12b: transacao nao e read-only'; END IF;
  RAISE NOTICE 'OK S11-S12 papel sem membership, sem atributos, read-only';
END $$;

DO $$ BEGIN RAISE NOTICE 'OK: sandbox 150 — 27 checagens'; END $$;

-- S14 (176): chat.tags so mostra criativo que EXISTE nos packs da conversa. O dono pode
-- ter tagueado criativos de packs que o convidado nao recebeu; sem o filtro por nome da view, o
-- nome deles vazaria por aqui. Sabotagem: tirar o filtro de chat.tags -> falha, desde
-- que o dono tenha tag em criativo fora do pack (no lab, o pack compartilhado tem).
DO $$
DECLARE n bigint; total bigint;
BEGIN
  SELECT count(*) INTO total FROM tags;
  SELECT count(*) INTO n FROM tags t WHERE NOT EXISTS (SELECT 1 FROM ads a WHERE a.anuncio = t.anuncio);
  IF n > 0 THEN RAISE EXCEPTION 'FALHOU S14: % tags de criativos fora dos packs da conversa', n; END IF;
  RAISE NOTICE 'OK S14 tags so de criativos do escopo (% linhas)', total;
END $$;
