-- Volta atrás da 202. A configuração do PostgREST sai ANTES da função: sem a função e
-- com a configuração, toda chamada da API falharia.
BEGIN;
ALTER ROLE authenticator RESET pgrst.db_pre_request;
NOTIFY pgrst, 'reload config';
COMMIT;
-- Só depois que o PostgREST recarregou (segundos):
DROP FUNCTION IF EXISTS public.cancel_tagged_request(text);
DROP FUNCTION IF EXISTS public.hk_tag_request();
