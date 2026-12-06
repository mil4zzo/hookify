-- Volta atrás da 205: o chat volta para a v201, a write_ad_statuses volta a ser a da 203
-- (inteira, sem a lista), e a v205, a write_ad_statuses_ids e o índice saem.
-- Antes: ANALYTICS_MANAGER_COLUMNS_RPC=fetch_manager_rankings_v201 e o backend de antes
-- deste deploy (o novo chama write_ad_statuses_ids).
BEGIN;

CREATE OR REPLACE FUNCTION public.chat_manager_rankings(p_token uuid, p_actor_id uuid, p_date_start date, p_date_stop date, p_group_by text, p_pack_ids uuid[], p_campaign_name_contains text DEFAULT NULL::text, p_adset_name_contains text DEFAULT NULL::text, p_ad_name_contains text DEFAULT NULL::text, p_lead_period_starts date[] DEFAULT NULL::date[], p_limit integer DEFAULT 5000, p_action_type text DEFAULT NULL::text)
 RETURNS SETOF json
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
  v_scope record;
  v_allowed uuid[];
BEGIN
  IF p_token IS NULL OR p_actor_id IS NULL OR p_pack_ids IS NULL OR pg_catalog.cardinality(p_pack_ids) = 0
     OR p_date_start IS NULL OR p_date_stop IS NULL THEN
    RAISE EXCEPTION 'chat_manager_rankings: token, ator, packs e datas sao obrigatorios' USING ERRCODE = '22023';
  END IF;
  SELECT s.pairs, s.fence_start, s.fence_stop INTO v_scope
  FROM chat.query_scopes s
  WHERE s.token = p_token AND s.expires_at > pg_catalog.now();
  IF NOT FOUND THEN
    RAISE EXCEPTION 'chat_manager_rankings: escopo inexistente ou vencido' USING ERRCODE = '42501';
  END IF;
  SELECT pg_catalog.array_agg((e->>'pack_id')::uuid) INTO v_allowed
  FROM pg_catalog.jsonb_array_elements(v_scope.pairs) e;
  IF NOT (p_pack_ids <@ coalesce(v_allowed, ARRAY[]::uuid[])) THEN
    RAISE EXCEPTION 'chat_manager_rankings: pack fora do escopo da conversa' USING ERRCODE = '42501';
  END IF;
  IF p_date_start > p_date_stop OR p_date_start < v_scope.fence_start OR p_date_stop > v_scope.fence_stop THEN
    RAISE EXCEPTION 'chat_manager_rankings: periodo fora do historico disponivel (% a %)',
      v_scope.fence_start, v_scope.fence_stop USING ERRCODE = '22023';
  END IF;
  -- A função do Manager confere auth.uid() = p_user_id: o ator, local a esta transação.
  PERFORM pg_catalog.set_config('request.jwt.claim.sub', p_actor_id::text, true);
  PERFORM pg_catalog.set_config('request.jwt.claims', pg_catalog.json_build_object('sub', p_actor_id)::text, true);
  RETURN QUERY
  SELECT r FROM public.fetch_manager_rankings_v201(
    p_user_id => p_actor_id,
    p_date_start => p_date_start,
    p_date_stop => p_date_stop,
    p_group_by => p_group_by,
    p_pack_ids => p_pack_ids,
    p_campaign_name_contains => p_campaign_name_contains,
    p_adset_name_contains => p_adset_name_contains,
    p_ad_name_contains => p_ad_name_contains,
    p_action_type => p_action_type,
    p_include_leadscore => true,
    p_include_available_conversion_types => false,
    p_limit => greatest(1, least(coalesce(p_limit, 5000), 20000)),
    p_order_by => 'spend',
    p_lead_period_starts => p_lead_period_starts
  ) r;
END
$function$

;

CREATE OR REPLACE FUNCTION public.write_ad_statuses(p_user_id uuid, p_ad_ids text[], p_statuses text[])
RETURNS integer
LANGUAGE sql SECURITY INVOKER SET search_path TO '' AS $fn$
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
$fn$;

DROP FUNCTION IF EXISTS public.write_ad_statuses_ids(uuid, text[], text[]);
DROP FUNCTION IF EXISTS public.fetch_manager_rankings_v205(uuid, date, date, text, uuid[], text[], text, text, text, text, boolean, boolean, integer, integer, text, text, boolean, text, date[], text[]);
DROP INDEX IF EXISTS public.ad_pack_inventory_user_campaign_idx;

COMMIT;
