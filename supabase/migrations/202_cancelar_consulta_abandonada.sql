-- 202: a consulta que ninguém vai ler passa a poder ser cancelada.
--
-- O problema (medido em 2026-12-05): o cliente que desiste NÃO para a consulta. Abortar
-- a chamada HTTP ao PostgREST com 1,5 s deixou a consulta ativa no pg_stat_activity até
-- o teto do papel. Incidente do mesmo dia: F5 no meio da carga fria do Manager (13 packs
-- x 7 semanas) pôs DUAS consultas idênticas no disco; as duas morreram nos 20 s, e
-- sozinha, um minuto depois, levou 5,3 s.
--
-- O mecanismo:
--   1. O backend manda em cada consulta pesada o cabeçalho `x-hk-req` (32 hex aleatórios).
--   2. `hk_tag_request` roda antes de TODA chamada do PostgREST (db-pre-request) e copia
--      a etiqueta para o application_name, só durante a transação (set_config local) —
--      é o único campo de outra sessão que o pg_stat_activity mostra.
--   3. Quando o navegador desiste, o backend chama `cancel_tagged_request(etiqueta)`
--      (só service_role), que faz pg_cancel_backend no pid que carrega a etiqueta.
--
-- Por que é seguro rodar em toda chamada: nunca lança erro (um erro aqui derrubaria
-- TODA a API), não lê tabela, e sem o cabeçalho não faz nada. Volta atrás:
-- 202_rollback.sql.
BEGIN;

CREATE OR REPLACE FUNCTION public.hk_tag_request() RETURNS void
LANGUAGE plpgsql SET search_path TO '' AS $$
DECLARE
  v text;
BEGIN
  v := pg_catalog.current_setting('request.headers', true)::json ->> 'x-hk-req';
  IF v ~ '^[0-9a-f]{32}$' THEN
    PERFORM pg_catalog.set_config('application_name', 'hk:' || v, true);
  END IF;
EXCEPTION WHEN OTHERS THEN
  NULL; -- nunca derrubar a chamada por causa da etiqueta
END;
$$;

COMMENT ON FUNCTION public.hk_tag_request() IS
  'db-pre-request do PostgREST (202): copia o cabecalho x-hk-req para o application_name da transacao, para cancel_tagged_request achar a consulta.';

-- Roda sob o papel da chamada: todo papel que chega pelo PostgREST precisa executá-la,
-- senão a chamada inteira falha. Não vai para PUBLIC (149: nada de public por PUBLIC).
REVOKE ALL ON FUNCTION public.hk_tag_request() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.hk_tag_request() TO anon, authenticated, service_role;

CREATE OR REPLACE FUNCTION public.cancel_tagged_request(p_tag text) RETURNS integer
LANGUAGE sql SECURITY DEFINER SET search_path TO '' AS $$
  -- `materialized`: o filtro roda ANTES do cancelamento. Com tudo num WHERE só, o
  -- planejador avaliou pg_cancel_backend em sessão de superusuário (erro 42501,
  -- visto no primeiro teste em produção).
  WITH alvo AS MATERIALIZED (
    SELECT a.pid
    FROM pg_catalog.pg_stat_activity a
    WHERE p_tag ~ '^[0-9a-f]{32}$'
      AND a.application_name = 'hk:' || p_tag
      AND a.usename = 'authenticator'
      AND a.state = 'active'
      AND a.pid <> pg_catalog.pg_backend_pid()
  )
  SELECT (count(*) FILTER (WHERE pg_catalog.pg_cancel_backend(alvo.pid)))::integer FROM alvo;
$$;

COMMENT ON FUNCTION public.cancel_tagged_request(text) IS
  'Cancela a consulta que carrega a etiqueta (202). So o backend (service_role): a etiqueta e aleatoria por chamada.';

REVOKE ALL ON FUNCTION public.cancel_tagged_request(text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cancel_tagged_request(text) TO service_role;

ALTER ROLE authenticator SET pgrst.db_pre_request TO 'public.hk_tag_request';
NOTIFY pgrst, 'reload config';

-- Prova: os papéis do PostgREST executam a etiqueta; só o service_role cancela.
DO $$
BEGIN
  IF NOT (has_function_privilege('anon', 'public.hk_tag_request()', 'execute')
      AND has_function_privilege('authenticated', 'public.hk_tag_request()', 'execute')
      AND has_function_privilege('service_role', 'public.hk_tag_request()', 'execute')) THEN
    RAISE EXCEPTION '202: algum papel do PostgREST não executa hk_tag_request — toda chamada dele falharia';
  END IF;
  IF has_function_privilege('anon', 'public.cancel_tagged_request(text)', 'execute')
     OR has_function_privilege('authenticated', 'public.cancel_tagged_request(text)', 'execute') THEN
    RAISE EXCEPTION '202: cancel_tagged_request aberto a quem não é o backend';
  END IF;
  IF NOT pg_has_role('postgres', 'pg_signal_backend', 'member') THEN
    RAISE EXCEPTION '202: postgres sem pg_signal_backend — o cancelamento não funcionaria';
  END IF;
END $$;

COMMIT;
