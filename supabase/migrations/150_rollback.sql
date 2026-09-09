-- Rollback da 150: remove tudo que ela criou. Nada do app depende disto ate o
-- passo 5 do plano do Chat Analista; conversas gravadas (se houver) sao perdidas.
BEGIN;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'cron') THEN
    PERFORM cron.unschedule('chat_sweep_query_scopes');
  END IF;
EXCEPTION WHEN OTHERS THEN NULL;  -- job inexistente
END $$;
DROP FUNCTION IF EXISTS public.chat_open_scope(uuid, uuid[], text, integer);
DROP FUNCTION IF EXISTS public.chat_open_scope(jsonb, integer, numeric, date, date, integer);  -- assinatura da 1a versao
DROP FUNCTION IF EXISTS public.chat_close_scope(uuid);
DROP FUNCTION IF EXISTS public.chat_claim_lease(uuid, uuid, integer);
DROP FUNCTION IF EXISTS public.chat_release_lease(uuid, uuid);
DROP TABLE IF EXISTS public.chat_user_leases;
DROP TABLE IF EXISTS public.chat_messages;
DROP TABLE IF EXISTS public.chat_conversations;
DROP SCHEMA IF EXISTS chat CASCADE;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'chat_readonly') THEN
    EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM chat_readonly', current_database());
    DROP ROLE chat_readonly;
  END IF;
END $$;
COMMIT;
