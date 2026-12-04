-- 197: a consulta do Manager para o chat (196) passa a aceitar o EVENTO de conversão.
--
-- POR QUE
-- Sem `p_action_type`, a função do Manager devolve `conversions` vazio e o total de
-- resultados zerado. A economia do lead não usa resultados (por isso a 196 não pedia), mas
-- a conferência automática chat × Manager (app/services/chat/parity.py, roda a cada
-- deploy) compara TAMBÉM resultados, CPR e taxa de conversão — e precisa da tela com o
-- evento selecionado, como a pessoa vê.
--
-- O QUE MUDA: só o parâmetro novo, no fim (DEFAULT NULL = a 196 exata). Chamadas por nome
-- seguem iguais. Validação de token, packs, cerca e privilégios: idênticos à 196.
BEGIN;

DROP FUNCTION public.chat_manager_rankings(uuid, uuid, date, date, text, uuid[], text, text, text, date[], integer);

CREATE FUNCTION public.chat_manager_rankings(
  p_token uuid,
  p_actor_id uuid,
  p_date_start date,
  p_date_stop date,
  p_group_by text,
  p_pack_ids uuid[],
  p_campaign_name_contains text DEFAULT NULL,
  p_adset_name_contains text DEFAULT NULL,
  p_ad_name_contains text DEFAULT NULL,
  p_lead_period_starts date[] DEFAULT NULL,
  p_limit integer DEFAULT 5000,
  p_action_type text DEFAULT NULL
) RETURNS SETOF json
  LANGUAGE plpgsql SECURITY DEFINER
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
  SELECT r FROM public.fetch_manager_rankings_v184(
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
$function$;

REVOKE ALL ON FUNCTION public.chat_manager_rankings(uuid, uuid, date, date, text, uuid[], text, text, text, date[], integer, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.chat_manager_rankings(uuid, uuid, date, date, text, uuid[], text, text, text, date[], integer, text) TO service_role;

COMMENT ON FUNCTION public.chat_manager_rankings(uuid, uuid, date, date, text, uuid[], text, text, text, date[], integer, text) IS
  '196/197: a consulta do Manager (fetch_manager_rankings_v184) para o chat, pelo token do escopo da mensagem, com o evento opcional. So service_role.';

COMMIT;
