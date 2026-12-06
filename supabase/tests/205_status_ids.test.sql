-- ===========================================================================
-- Teste da migration 205 — write_ad_statuses_ids (QUAIS anúncios mudaram)
-- ===========================================================================
--
-- I1. Devolve os ids que mudaram, em ordem — e só eles (o igual não entra).
-- I2. Repetir devolve vazio (não NULL: o backend itera a lista).
-- I3. A write_ad_statuses da 203 vira a contagem desta (backend antigo segue igual).
-- I4. anon não executa.
--
-- A v205 em si tem diferencial próprio (backend/scripts/diff_manager_v205.py): sem a
-- lista é a v201 byte a byte; com ela, as linhas tocadas idênticas às da tela inteira.
--
-- COMO RODAR (laboratório, com a 205 aplicada)
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/205_status_ids.test.sql
-- ===========================================================================

BEGIN;

CREATE FUNCTION pg_temp.expect(rotulo text, obtido text, esperado text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF obtido IS DISTINCT FROM esperado THEN
    RAISE EXCEPTION 'FALHOU %: obtido=% esperado=%', rotulo, obtido, esperado;
  END IF;
  RAISE NOTICE 'ok %', rotulo;
END $$;

CREATE TEMP TABLE alvo AS
  SELECT a.user_id, (array_agg(a.ad_id ORDER BY a.ad_id))[1:3] ids
  FROM public.ads a GROUP BY a.user_id HAVING count(*) >= 3 ORDER BY count(*) DESC LIMIT 1;

SELECT (SELECT user_id FROM alvo) dono, (SELECT ids::text FROM alvo) ids \gset

-- estado conhecido: [ACTIVE, ACTIVE, ACTIVE]
UPDATE public.ads SET effective_status = 'ACTIVE'
 WHERE user_id = :'dono'::uuid AND ad_id = ANY(:'ids'::text[]);

-- entrada fora de ordem; o 2º fica igual
SELECT pg_temp.expect('I1', public.write_ad_statuses_ids(:'dono'::uuid,
  ARRAY[(:'ids'::text[])[3], (:'ids'::text[])[2], (:'ids'::text[])[1]], ARRAY['PAUSED', 'ACTIVE', 'PAUSED'])::text,
  ARRAY[(:'ids'::text[])[1], (:'ids'::text[])[3]]::text);
SELECT pg_temp.expect('I2', public.write_ad_statuses_ids(:'dono'::uuid, :'ids'::text[], ARRAY['PAUSED', 'ACTIVE', 'PAUSED'])::text, '{}');
SELECT pg_temp.expect('I3', public.write_ad_statuses(:'dono'::uuid, :'ids'::text[], ARRAY['ACTIVE', 'ACTIVE', 'ACTIVE'])::text, '2');
SELECT pg_temp.expect('I4', has_function_privilege('anon', 'public.write_ad_statuses_ids(uuid, text[], text[])', 'execute')::text, 'false');

ROLLBACK;
