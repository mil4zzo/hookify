-- 203: gravar o status dos anúncios numa chamada só.
--
-- Antes: `_write_local_statuses` mandava um UPDATE por lote de 200 anúncios e por status.
-- O sync on-focus de 13 packs (8,3 mil anúncios) virava ~40 idas e voltas ao banco, ~1 s
-- de banco a cada 5 min mesmo sem nada mudado. Agora é UMA chamada com a lista inteira.
--
-- O que se preserva do caminho antigo:
--   * só grava o que difere (`is distinct from` = o antigo `is.null or neq`), e devolve
--     quantas linhas mudaram — é o `changed_ads` que decide se o frontend recarrega;
--   * trava as linhas em ordem de ad_id antes de gravar (anti-deadlock 40P01: o toggle e
--     o sync gravam as mesmas linhas em paralelo);
--   * escopo por `p_user_id` explícito. SECURITY INVOKER: chamada com o JWT do usuário
--     passa pela RLS de `ads` (ads_modify_own), então um user_id alheio não grava nada;
--     o service_role (pack compartilhado, silo do dono) passa direto, como antes.
BEGIN;

CREATE OR REPLACE FUNCTION public.write_ad_statuses(p_user_id uuid, p_ad_ids text[], p_statuses text[])
RETURNS integer
LANGUAGE sql SECURITY INVOKER SET search_path TO '' AS $$
  WITH novo AS (
    SELECT u.ad_id, u.st
    FROM unnest(p_ad_ids, p_statuses) AS u(ad_id, st)
    WHERE u.ad_id IS NOT NULL AND u.st IS NOT NULL AND u.st <> ''
  ),
  trava AS MATERIALIZED (
    SELECT a.ad_id
    FROM public.ads a
    JOIN novo n ON n.ad_id = a.ad_id
    WHERE a.user_id = p_user_id AND a.effective_status IS DISTINCT FROM n.st
    ORDER BY a.ad_id
    FOR UPDATE OF a
  ),
  gravado AS (
    UPDATE public.ads a
    SET effective_status = n.st
    FROM novo n, trava t
    WHERE a.user_id = p_user_id AND a.ad_id = n.ad_id AND t.ad_id = a.ad_id
      AND a.effective_status IS DISTINCT FROM n.st
    RETURNING 1
  )
  SELECT count(*)::integer FROM gravado;
$$;

COMMENT ON FUNCTION public.write_ad_statuses(uuid, text[], text[]) IS
  'Grava ads.effective_status em lote, so o que difere, travando em ordem de ad_id (203). Devolve quantas linhas mudaram.';

REVOKE ALL ON FUNCTION public.write_ad_statuses(uuid, text[], text[]) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.write_ad_statuses(uuid, text[], text[]) TO authenticated, service_role;

DO $$
BEGIN
  IF has_function_privilege('anon', 'public.write_ad_statuses(uuid, text[], text[])', 'execute') THEN
    RAISE EXCEPTION '203: write_ad_statuses aberto a anon';
  END IF;
  IF NOT has_function_privilege('authenticated', 'public.write_ad_statuses(uuid, text[], text[])', 'execute') THEN
    RAISE EXCEPTION '203: authenticated sem execute — o sync do próprio usuário falharia';
  END IF;
END $$;

COMMIT;
