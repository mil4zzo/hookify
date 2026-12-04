-- Volta atrás da 199: devolve a config de 40 s da 164 (que, de todo modo, não muda o teto
-- real — ver o cabeçalho da 199).
BEGIN;
ALTER FUNCTION public.fetch_manager_rankings_v162(uuid, date, date, text, uuid[], text[], text, text, text, text, boolean, boolean, integer, integer, text, text, boolean, text)
  SET statement_timeout TO '40s';
ALTER FUNCTION public.fetch_manager_rankings_v161(uuid, date, date, text, uuid[], text[], text, text, text, text, boolean, boolean, integer, integer, text, text, boolean, text)
  SET statement_timeout TO '40s';
COMMIT;
