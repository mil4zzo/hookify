-- RLS das tabelas do chat (150): o usuario le SO o que e dele, e nao escreve
-- (toda escrita e do backend por service role). Roda como hookify_lab numa
-- transacao e termina em ROLLBACK.
--
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/150_rls.test.sql
--
-- Sabotagem que TEM de fazer este teste falhar: trocar a policy de
-- chat_conversations por USING (true) -> falha em R2.
\set ON_ERROR_STOP on
\pset pager off
BEGIN;

CREATE TEMP TABLE t_ids AS SELECT gen_random_uuid() AS a, gen_random_uuid() AS b;
INSERT INTO auth.users (id) SELECT a FROM t_ids ON CONFLICT DO NOTHING;
INSERT INTO auth.users (id) SELECT b FROM t_ids ON CONFLICT DO NOTHING;

INSERT INTO public.chat_conversations (id, user_id, pack_ids, focus_date_start, focus_date_stop, title)
SELECT '11111111-1111-4111-8111-111111111111', a, ARRAY[gen_random_uuid()], '2026-08-01', '2026-08-31', 'de A' FROM t_ids;
INSERT INTO public.chat_conversations (id, user_id, pack_ids, focus_date_start, focus_date_stop, title)
SELECT '22222222-2222-4222-8222-222222222222', b, ARRAY[gen_random_uuid()], '2026-08-01', '2026-08-31', 'de B' FROM t_ids;
INSERT INTO public.chat_messages (conversation_id, user_id, role, content)
SELECT '11111111-1111-4111-8111-111111111111', a, 'user', 'pergunta de A' FROM t_ids;
INSERT INTO public.chat_messages (conversation_id, user_id, role, content)
SELECT '22222222-2222-4222-8222-222222222222', b, 'user', 'pergunta de B' FROM t_ids;
INSERT INTO public.chat_user_leases (user_id, busy_until, message_id) SELECT b, now() + interval '1 minute', gen_random_uuid() FROM t_ids;

-- como o usuario A, pelo caminho do PostgREST (papel authenticated + claims)
SELECT set_config('request.jwt.claims', json_build_object('sub', (SELECT a FROM t_ids), 'role', 'authenticated')::text, true);
SET LOCAL ROLE authenticated;

DO $$
DECLARE n bigint; t text;
BEGIN
  SELECT count(*), min(title) INTO n, t FROM public.chat_conversations;
  IF n <> 1 OR t <> 'de A' THEN RAISE EXCEPTION 'FALHOU R1: A ve % conversa(s) (%), esperado so a sua', n, t; END IF;
  SELECT count(*) INTO n FROM public.chat_conversations WHERE id = '22222222-2222-4222-8222-222222222222';
  IF n <> 0 THEN RAISE EXCEPTION 'FALHOU R2: A le a conversa de B'; END IF;
  SELECT count(*) INTO n FROM public.chat_messages;
  IF n <> 1 THEN RAISE EXCEPTION 'FALHOU R3: A ve % mensagem(ns), esperado 1', n; END IF;
  SELECT count(*) INTO n FROM public.chat_user_leases;
  IF n <> 0 THEN RAISE EXCEPTION 'FALHOU R4: A ve o lease de B'; END IF;
  -- sem policy de escrita: insert/update/delete negados
  BEGIN
    INSERT INTO public.chat_conversations (user_id, pack_ids, focus_date_start, focus_date_stop)
    VALUES ((current_setting('request.jwt.claims')::json->>'sub')::uuid, ARRAY[gen_random_uuid()], '2026-08-01', '2026-08-31');
    RAISE EXCEPTION 'FALHOU R5: authenticated inseriu conversa';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    UPDATE public.chat_messages SET content = 'x';
    IF FOUND THEN RAISE EXCEPTION 'FALHOU R6: authenticated alterou mensagem'; END IF;
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    PERFORM public.chat_claim_lease((current_setting('request.jwt.claims')::json->>'sub')::uuid, gen_random_uuid(), 60);
    RAISE EXCEPTION 'FALHOU R7: authenticated executou chat_claim_lease';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  RAISE NOTICE 'OK: RLS do chat — 7 checagens';
END $$;

ROLLBACK;
