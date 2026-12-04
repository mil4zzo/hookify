-- 199: tira o "teto de 40 s" das funções do Manager. Todas as leituras ficam nos 20 s
-- do papel `authenticated` (159).
--
-- O `SET statement_timeout TO '40s'` da 164 nunca valeu (descoberto em 2026-12-04): o
-- teto é armado no início do comando, e o SET da função roda dentro dele sem rearmá-lo.
-- Prova em produção: sessão com 1 s + função com 5 s + pg_sleep(2) = cancelada em 1,0 s.
-- O que existia de fato era o teto de 20 s do papel — a config só enganava quem lia.
--
-- E a razão dos 40 s saiu: com a 198, a carga fria da EI.32 (11 packs, que caía nos
-- 20 s) mediu 11,3 s. Decisão do idealizador (2026-12-04): padronizar em 20 s.
--
-- A v184 (a função viva) nunca teve a config; ficaram só a v161 e a v162 (voltas atrás
-- por env). É a própria volta atrás que a 164 documentou. Volta atrás desta:
-- 199_rollback.sql.
BEGIN;

ALTER FUNCTION public.fetch_manager_rankings_v162(uuid, date, date, text, uuid[], text[], text, text, text, text, boolean, boolean, integer, integer, text, text, boolean, text)
  RESET statement_timeout;
ALTER FUNCTION public.fetch_manager_rankings_v161(uuid, date, date, text, uuid[], text[], text, text, text, text, boolean, boolean, integer, integer, text, text, boolean, text)
  RESET statement_timeout;

-- Prova: nenhuma função do Manager com teto próprio, e o plan_cache_mode continua lá.
DO $$
DECLARE
  r record;
BEGIN
  FOR r IN SELECT p.oid::regprocedure AS f, p.proconfig FROM pg_proc p
           WHERE p.proname LIKE 'fetch_manager_rankings_v1%' AND p.pronamespace = 'public'::regnamespace LOOP
    IF array_to_string(r.proconfig, ',') LIKE '%statement_timeout%' THEN
      RAISE EXCEPTION '199: % ainda tem statement_timeout próprio: %', r.f, r.proconfig;
    END IF;
    IF NOT ('plan_cache_mode=force_custom_plan' = ANY(r.proconfig)) THEN
      RAISE EXCEPTION '199: % perdeu o plan_cache_mode: %', r.f, r.proconfig;
    END IF;
  END LOOP;
END;
$$;

COMMIT;
