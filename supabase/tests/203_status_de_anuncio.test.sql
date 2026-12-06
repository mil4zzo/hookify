-- ===========================================================================
-- Teste da migration 203 — write_ad_statuses (status de anúncio numa chamada)
-- ===========================================================================
--
-- S1. Mesmo valor não conta nem grava.
-- S2. NULL e valor diferente contam (o antigo `is.null or neq`).
-- S3. Repetir a mesma chamada devolve 0.
-- S4. Status vazio/NULL na entrada é ignorado (não apaga verdade conhecida).
-- S5. authenticated com OUTRO sub não grava no silo alheio (RLS de `ads`).
-- S6. authenticated dono grava.
-- S7. anon não executa.
--
-- COMO RODAR (laboratório, com a 203 aplicada)
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/203_status_de_anuncio.test.sql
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
  FROM public.ads a GROUP BY a.user_id HAVING count(*) >= 3 ORDER BY count(*) DESC LIMIT 2;

SELECT (SELECT user_id FROM alvo LIMIT 1) dono, (SELECT user_id FROM alvo OFFSET 1 LIMIT 1) outro,
       (SELECT ids::text FROM alvo LIMIT 1) ids \gset

-- estado conhecido: [NULL, ACTIVE, ACTIVE]
UPDATE public.ads SET effective_status = CASE WHEN ad_id = (:'ids'::text[])[1] THEN NULL ELSE 'ACTIVE' END
 WHERE user_id = :'dono'::uuid AND ad_id = ANY(:'ids'::text[]);

SELECT pg_temp.expect('S1', public.write_ad_statuses(:'dono'::uuid, (:'ids'::text[])[2:3], ARRAY['ACTIVE','ACTIVE'])::text, '0');
SELECT pg_temp.expect('S2', public.write_ad_statuses(:'dono'::uuid, :'ids'::text[], ARRAY['ACTIVE','PAUSED','ACTIVE'])::text, '2');
SELECT pg_temp.expect('S2 gravou', (SELECT string_agg(coalesce(effective_status,'∅'), ',' ORDER BY ad_id)
  FROM public.ads WHERE user_id = :'dono'::uuid AND ad_id = ANY(:'ids'::text[])), 'ACTIVE,PAUSED,ACTIVE');
SELECT pg_temp.expect('S3', public.write_ad_statuses(:'dono'::uuid, :'ids'::text[], ARRAY['ACTIVE','PAUSED','ACTIVE'])::text, '0');
SELECT pg_temp.expect('S4', public.write_ad_statuses(:'dono'::uuid, :'ids'::text[], ARRAY['', NULL, 'ACTIVE'])::text, '0');

SELECT set_config('request.jwt.claims', json_build_object('sub', :'outro', 'role', 'authenticated')::text, true);
SET LOCAL ROLE authenticated;
SELECT pg_temp.expect('S5', public.write_ad_statuses(:'dono'::uuid, :'ids'::text[], ARRAY['DELETED','DELETED','DELETED'])::text, '0');
RESET ROLE;

SELECT set_config('request.jwt.claims', json_build_object('sub', :'dono', 'role', 'authenticated')::text, true);
SET LOCAL ROLE authenticated;
SELECT pg_temp.expect('S6', public.write_ad_statuses(:'dono'::uuid, :'ids'::text[], ARRAY['DELETED','DELETED','DELETED'])::text, '3');
RESET ROLE;

SELECT pg_temp.expect('S7', has_function_privilege('anon', 'public.write_ad_statuses(uuid, text[], text[])', 'execute')::text, 'false');

ROLLBACK;
