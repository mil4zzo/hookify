-- 220 — Renomear campanha/conjunto/anúncio no Meta chega ao pack inteiro, não só aos dias
-- que o refresh rebusca.
--
-- ACHADO (EI.34, 20/12): o refresh congelava o nome no primeiro valor visto (ads_enricher
-- sobrescrevia o nome do /insights pelo gravado em `ads`). Campanhas reaproveitadas do EI.32/33
-- e renomeadas para "...34" no gerenciador seguiam "EUINVESTIDOR32" no Hookify — provado na
-- API: o /insights (síncrono e assíncrono) já devolvia o nome novo, inclusive em dia ANTERIOR à
-- renomeação. O backend passa a usar o nome do Meta; esta migration resolve o que sobra:
-- o refresh só reenvia os últimos ~8 dias, e sem ela um anúncio renomeado ficaria com o nome
-- velho nos dias antigos do pack — duas linhas no Manager (o agrupamento é pelo ad_name).
--
-- O QUE MUDA em `upsert_ad_metrics_changed` (212): um passo 0, antes do INSERT/UPDATE.
--   Para cada anúncio do lote, compara o nome recebido com o da linha MAIS RECENTE já gravada
--   daquele anúncio NAQUELE pack (1 sonda de índice pela PK, a página que o passo 2 já lê).
--   Se difere, grava o nome novo nos dias do anúncio no pack que NÃO estão no lote — os que
--   estão no lote o passo 2 regrava, com o carimbo do payload, como sempre.
--   • Só no pack do lote: pack fechado (não faz refresh) guarda o nome da época dele.
--   • Nome vazio recebido não apaga o gravado (coalesce/nullif).
--   • Só as colunas de nome PRESENTES no payload entram; sem nenhuma, o passo 0 não roda.
--   • Sem renomeação (o caso de quase todo refresh) não há escrita nova.
--   O rollup (128) segue sozinho: o trigger de UPDATE já compara ad_name.
--   Retorno ganha "renamed" (linhas fora do lote que receberam o nome novo).
--
-- SEGURANÇA: igual à 212 — SECURITY INVOKER (RLS da tabela), EXECUTE só authenticated e
-- service_role.
--
-- Pode ser aplicada antes ou depois do deploy do backend (assinatura e retorno compatíveis):
--   psql -v ON_ERROR_STOP=1 -1 -f supabase/migrations/220_renomear_chega_ao_pack_inteiro.sql

CREATE OR REPLACE FUNCTION public.upsert_ad_metrics_changed(p_rows jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path TO 'public'
    AS $$
DECLARE
  v_cols     text[];
  v_set      text[];
  v_upd      text[];
  v_names    text[];
  v_inserted int := 0;
  v_updated  int := 0;
  v_renamed  int := 0;
BEGIN
  IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' OR jsonb_array_length(p_rows) = 0 THEN
    RETURN jsonb_build_object('inserted', 0, 'updated', 0, 'renamed', 0, 'sent', 0);
  END IF;

  -- Colunas = chaves do primeiro objeto (o PostgREST faz igual; o backend manda todas iguais).
  SELECT array_agg(k ORDER BY k) INTO v_cols FROM jsonb_object_keys(p_rows->0) k;
  IF NOT v_cols @> ARRAY['user_id', 'pack_id', 'ad_id', 'date'] THEN
    RAISE EXCEPTION 'upsert_ad_metrics_changed: cada linha precisa de user_id, pack_id, ad_id e date';
  END IF;
  -- Comparadas/regravadas: tudo menos a chave e o carimbo.
  v_set := array(SELECT c FROM unnest(v_cols) c
                 WHERE c NOT IN ('user_id', 'pack_id', 'ad_id', 'date', 'updated_at'));
  -- Regravadas quando mudam: as comparadas + o carimbo, se veio.
  v_upd := v_set || array(SELECT c FROM unnest(v_cols) c WHERE c = 'updated_at');
  v_names := array(SELECT c FROM unnest(v_cols) c WHERE c IN ('campaign_name', 'adset_name', 'ad_name'));

  -- 0. Renomeação: nome novo nos dias do anúncio (no pack) que não vieram no lote.
  IF cardinality(v_names) > 0 THEN
    EXECUTE format(
      'WITH p AS (
         SELECT * FROM jsonb_populate_recordset(null::public.ad_metrics, $1)
       ), n AS (
         SELECT DISTINCT ON (user_id, pack_id, ad_id) user_id, pack_id, ad_id, updated_at, %1$s
         FROM p ORDER BY user_id, pack_id, ad_id, date DESC
       ), ren AS (
         SELECT n.user_id, n.pack_id, n.ad_id, n.updated_at, %2$s
         FROM n
         CROSS JOIN LATERAL (
           SELECT %3$s FROM public.ad_metrics am
           WHERE am.user_id = n.user_id AND am.pack_id = n.pack_id AND am.ad_id = n.ad_id
           ORDER BY am.date DESC LIMIT 1
         ) g
         WHERE ROW(%4$s) IS DISTINCT FROM ROW(%5$s)
       )
       UPDATE public.ad_metrics am SET (%6$s, updated_at) = ROW(%7$s, coalesce(ren.updated_at, now()))
       FROM ren
       WHERE am.user_id = ren.user_id AND am.pack_id = ren.pack_id AND am.ad_id = ren.ad_id
         AND ROW(%8$s) IS DISTINCT FROM ROW(%9$s)
         AND NOT EXISTS (SELECT 1 FROM p WHERE p.user_id = am.user_id AND p.pack_id = am.pack_id
                                          AND p.ad_id = am.ad_id AND p.date = am.date)',
      -- %1 colunas de nome do lote
      (SELECT string_agg(quote_ident(c), ', ') FROM unnest(v_names) c),
      -- %2 nome efetivo: o recebido; vazio → o gravado
      (SELECT string_agg(format('coalesce(nullif(n.%1$I, %2$L), g.%1$I) AS %1$I', c, ''), ', ') FROM unnest(v_names) c),
      -- %3 nomes da linha mais recente gravada
      (SELECT string_agg(format('am.%1$I', c), ', ') FROM unnest(v_names) c),
      -- %4/%5 gravado × efetivo
      (SELECT string_agg(format('g.%1$I', c), ', ') FROM unnest(v_names) c),
      (SELECT string_agg(format('coalesce(nullif(n.%1$I, %2$L), g.%1$I)', c, ''), ', ') FROM unnest(v_names) c),
      -- %6/%7 SET
      (SELECT string_agg(quote_ident(c), ', ') FROM unnest(v_names) c),
      (SELECT string_agg(format('ren.%1$I', c), ', ') FROM unnest(v_names) c),
      -- %8/%9 só linha que difere
      (SELECT string_agg(format('am.%1$I', c), ', ') FROM unnest(v_names) c),
      (SELECT string_agg(format('ren.%1$I', c), ', ') FROM unnest(v_names) c))
    USING p_rows;
    GET DIAGNOSTICS v_renamed = ROW_COUNT;
  END IF;

  -- 1. Linha nova entra; a existente nem é travada.
  EXECUTE format(
    'INSERT INTO public.ad_metrics (%1$s) SELECT %1$s FROM jsonb_populate_recordset(null::public.ad_metrics, $1)
     ON CONFLICT (user_id, pack_id, ad_id, date) DO NOTHING',
    (SELECT string_agg(quote_ident(c), ', ') FROM unnest(v_cols) c))
  USING p_rows;
  GET DIAGNOSTICS v_inserted = ROW_COUNT;

  -- 2. Regrava só a linha do lote em que alguma coluna enviada mudou.
  IF cardinality(v_set) > 0 THEN
    EXECUTE format(
      'UPDATE public.ad_metrics am SET (%1$s) = ROW(%2$s)
       FROM jsonb_populate_recordset(null::public.ad_metrics, $1) n
       WHERE am.user_id = n.user_id AND am.pack_id = n.pack_id AND am.ad_id = n.ad_id AND am.date = n.date
         AND ROW(%3$s) IS DISTINCT FROM ROW(%4$s)',
      (SELECT string_agg(quote_ident(c), ', ') FROM unnest(v_upd) c),
      (SELECT string_agg('n.' || quote_ident(c), ', ') FROM unnest(v_upd) c),
      (SELECT string_agg('am.' || quote_ident(c), ', ') FROM unnest(v_set) c),
      (SELECT string_agg('n.' || quote_ident(c), ', ') FROM unnest(v_set) c))
    USING p_rows;
    GET DIAGNOSTICS v_updated = ROW_COUNT;
  END IF;

  RETURN jsonb_build_object('inserted', v_inserted, 'updated', v_updated, 'renamed', v_renamed,
                            'sent', jsonb_array_length(p_rows));
END;
$$;

REVOKE ALL ON FUNCTION public.upsert_ad_metrics_changed(jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.upsert_ad_metrics_changed(jsonb) FROM anon;
GRANT EXECUTE ON FUNCTION public.upsert_ad_metrics_changed(jsonb) TO authenticated, service_role;

COMMENT ON FUNCTION public.upsert_ad_metrics_changed(jsonb) IS
  'Upsert do refresh em ad_metrics (212 + 220): insere linha nova, só regrava a existente quando alguma coluna enviada (fora updated_at) mudou, e propaga renomeação (nome do lote ≠ linha mais recente gravada) aos demais dias do anúncio no MESMO pack. Colunas = chaves do payload. SECURITY INVOKER (RLS da tabela).';
