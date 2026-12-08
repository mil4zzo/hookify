-- 216: registro de chamadas à Meta (`meta_api_usage`) guarda 60 dias.
--
-- ACHADO (auditoria de 08/12): uma linha por chamada à Meta desde 29/04, sem limpeza —
-- 333 mil linhas, 213 MB (tabela + 4 índices), ~65 mil linhas novas por mês, crescendo na
-- proporção dos assinantes. Quem lê: a tela de admin (/meta-usage), que resume 24 h e 7 dias
-- e lista chamadas por período. 60 dias cobrem essa tela e uma comparação mês contra mês.
--
-- Mesmo mecanismo da 114 (pack_action_log): a função faz a limpeza, o pg_cron só dispara.
-- Sem o agendamento, a função continua chamável à mão — degrada, não quebra.
--
-- A primeira execução apaga ~190 mil linhas (usa meta_api_usage_created_idx). O arquivo
-- não encolhe no disco (só VACUUM FULL devolveria): o espaço liberado é reaproveitado
-- pelas linhas novas, e a tabela para de crescer.
--
-- COMO APLICAR: `psql -v ON_ERROR_STOP=1 -f` (o agendamento fica fora da transação).
-- Volta atrás: 216_rollback.sql (o que já foi apagado não volta).

BEGIN;

CREATE FUNCTION public.purge_meta_api_usage()
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $fn$
DECLARE
  deleted integer;
BEGIN
  DELETE FROM public.meta_api_usage
   WHERE created_at < now() - interval '60 days';
  GET DIAGNOSTICS deleted = ROW_COUNT;
  RETURN deleted;
END;
$fn$;

COMMENT ON FUNCTION public.purge_meta_api_usage() IS
  'Retenção de 60 dias do meta_api_usage (216). Agendada por pg_cron; chamável à mão.';

REVOKE ALL ON FUNCTION public.purge_meta_api_usage() FROM PUBLIC, anon, authenticated;

COMMIT;

DO $do$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'purge-meta-api-usage') THEN
    PERFORM cron.schedule('purge-meta-api-usage', '47 4 * * *', 'SELECT public.purge_meta_api_usage()');
  END IF;
END
$do$;
