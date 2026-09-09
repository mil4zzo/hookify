-- Teste do lease por usuario (150: chat_claim_lease / chat_release_lease).
-- Roda como hookify_lab numa transacao e termina em ROLLBACK.
--
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/150_lease.test.sql
--
-- Sabotagens que TEM de fazer este teste falhar:
--   (1) tirar o "WHERE ... busy_until <= now()" do ON CONFLICT  -> falha em L2
--   (2) release sem "AND message_id = p_message_id"              -> falha em L5
--   (3) trocar "<=" por "<" nao muda nada (mesmo instante e irreal); ok
\set ON_ERROR_STOP on
\pset pager off
BEGIN;

DO $$
DECLARE
  u uuid := gen_random_uuid();
  m1 uuid := gen_random_uuid();
  m2 uuid := gen_random_uuid();
  r jsonb;
BEGIN
  INSERT INTO auth.users (id) VALUES (u) ON CONFLICT DO NOTHING;

  -- L1: livre => claim
  r := public.chat_claim_lease(u, m1, 180);
  IF NOT (r->>'claimed')::boolean THEN RAISE EXCEPTION 'FALHOU L1: primeiro claim recusado: %', r; END IF;
  IF (r->>'message_id')::uuid <> m1 THEN RAISE EXCEPTION 'FALHOU L1b: message_id errado'; END IF;
  IF (r->>'busy_until')::timestamptz <= now() THEN RAISE EXCEPTION 'FALHOU L1c: busy_until nao esta no futuro'; END IF;

  -- L2: ocupado => recusa, e diz QUAL mensagem esta rodando
  r := public.chat_claim_lease(u, m2, 180);
  IF (r->>'claimed')::boolean THEN RAISE EXCEPTION 'FALHOU L2: segundo claim aceito com lease vivo'; END IF;
  IF (r->>'message_id')::uuid <> m1 THEN RAISE EXCEPTION 'FALHOU L2b: recusa nao aponta a mensagem em execucao'; END IF;

  -- L3: release por quem NAO detem (m2) nao solta
  IF public.chat_release_lease(u, m2) THEN RAISE EXCEPTION 'FALHOU L3: release por outra mensagem soltou o lease'; END IF;
  r := public.chat_claim_lease(u, m2, 180);
  IF (r->>'claimed')::boolean THEN RAISE EXCEPTION 'FALHOU L3b: lease solto por quem nao detinha'; END IF;

  -- L4: release pelo detentor solta; claim seguinte passa
  IF NOT public.chat_release_lease(u, m1) THEN RAISE EXCEPTION 'FALHOU L4: release pelo detentor devolveu false'; END IF;
  r := public.chat_claim_lease(u, m2, 180);
  IF NOT (r->>'claimed')::boolean THEN RAISE EXCEPTION 'FALHOU L4b: claim apos release recusado'; END IF;

  -- L5: lease VENCIDO (worker morto, sem release) => claim novo passa
  UPDATE public.chat_user_leases SET busy_until = now() - interval '1 second' WHERE user_id = u;
  r := public.chat_claim_lease(u, m1, 180);
  IF NOT (r->>'claimed')::boolean THEN RAISE EXCEPTION 'FALHOU L5: lease vencido nao foi tomado'; END IF;
  IF (r->>'message_id')::uuid <> m1 THEN RAISE EXCEPTION 'FALHOU L5b: message_id nao trocou'; END IF;

  -- L6: faixa de segundos (10..900) e argumentos obrigatorios
  PERFORM public.chat_release_lease(u, m1);
  r := public.chat_claim_lease(u, m1, 999999);
  IF (r->>'busy_until')::timestamptz > now() + interval '901 seconds' THEN RAISE EXCEPTION 'FALHOU L6: teto de 900 s ignorado'; END IF;
  BEGIN
    PERFORM public.chat_claim_lease(NULL, m1, 10);
    RAISE EXCEPTION 'FALHOU L6b: usuario NULL aceito';
  EXCEPTION WHEN SQLSTATE '22023' THEN NULL;
  END;

  -- L7: so service_role executa (anon/authenticated/public nao)
  IF has_function_privilege('anon', 'public.chat_claim_lease(uuid,uuid,integer)', 'execute')
     OR has_function_privilege('authenticated', 'public.chat_claim_lease(uuid,uuid,integer)', 'execute')
     OR has_function_privilege('public', 'public.chat_release_lease(uuid,uuid)', 'execute')
     OR NOT has_function_privilege('service_role', 'public.chat_claim_lease(uuid,uuid,integer)', 'execute') THEN
    RAISE EXCEPTION 'FALHOU L7: privilegios das RPCs de lease errados';
  END IF;

  RAISE NOTICE 'OK: lease 150 — 7 checagens';
END $$;

ROLLBACK;
