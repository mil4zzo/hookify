-- Volta atrás da 216: tira o agendamento e a função. O que já foi apagado não volta.
SELECT cron.unschedule('purge-meta-api-usage')
 WHERE EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'purge-meta-api-usage');
DROP FUNCTION IF EXISTS public.purge_meta_api_usage();
