-- 196: a consulta do Manager para o chat (economia do lead no chat).
--
-- POR QUE EXISTE
-- A ferramenta de economia do lead do chat (`get_lead_economics`) faz a conta de CPL Max,
-- CPL Real e Margem em Python, espelho exato da tela. Para o número ser o MESMO da tela,
-- a entrada também precisa ser: as linhas (gasto, packs da linha, histograma de notas e
-- histograma por vigência) saem da MESMA função que alimenta a tabela do Manager
-- (`fetch_manager_rankings_v184`).
--
-- Essa função só aceita ser chamada pelo próprio usuário logado
-- (`auth.uid() = p_user_id`), e o chat roda no servidor, com service role, sem o JWT do
-- usuário. Repassar o JWT da mensagem não serve: ele pode vencer no meio de uma resposta
-- de até 3 minutos.
--
-- O QUE FAZ
-- Recebe o TOKEN do escopo da mensagem (chat.query_scopes, cunhado por chat_open_scope só
-- para packs que o ator lê), confere que ele vale, que os packs pedidos estão nele e que
-- as datas estão na cerca, e chama a função do Manager COMO o ator (claim `sub` local à
-- transação). A função do Manager continua aplicando o acesso dela (resolve_pack_access).
-- Só service_role executa.
--
-- Manutenção: quando o Manager trocar de versão (config ANALYTICS_MANAGER_COLUMNS_RPC),
-- esta função troca junto — `test_chat_lead_economics.py` quebra se as duas divergirem.
--
-- TETO DE TEMPO: 8 s (o do service_role), não os 20 s da tela. `SET statement_timeout` na
-- função NÃO mudaria isso: o teto vale a partir do início do comando e a troca dentro da
-- função não o rearma (provado no lab e em produção, PG 17.6, 2026-12-04). A ferramenta
-- devolve o 57014 ao modelo como "encurte o período ou filtre por nome".
BEGIN;

CREATE OR REPLACE FUNCTION public.chat_manager_rankings(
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
  p_limit integer DEFAULT 5000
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
    p_include_leadscore => true,
    p_include_available_conversion_types => false,
    p_limit => greatest(1, least(coalesce(p_limit, 5000), 20000)),
    p_order_by => 'spend',
    p_lead_period_starts => p_lead_period_starts
  ) r;
END
$function$;

REVOKE ALL ON FUNCTION public.chat_manager_rankings(uuid, uuid, date, date, text, uuid[], text, text, text, date[], integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.chat_manager_rankings(uuid, uuid, date, date, text, uuid[], text, text, text, date[], integer) TO service_role;

COMMENT ON FUNCTION public.chat_manager_rankings(uuid, uuid, date, date, text, uuid[], text, text, text, date[], integer) IS
  '196: a consulta do Manager (fetch_manager_rankings_v184) para o chat, pelo token do escopo da mensagem. So service_role.';

COMMIT;
