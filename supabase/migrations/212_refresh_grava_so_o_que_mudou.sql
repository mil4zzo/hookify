-- 212 — O refresh do pack grava em ad_metrics só a linha nova ou a que mudou.
--
-- ACHADO (pg_stat_statements desde 16/09, medido em 07/12): o upsert de ad_metrics do
-- refresh é a escrita mais cara do app: ~28 mil chamadas, ~3.450 s, ~2.700 páginas, 123
-- páginas sujas e ~530 KB de WAL POR CHAMADA (~14 GB no total). O refresh reenvia os
-- últimos ~8 dias de cada anúncio (janela de atribuição + hoje), várias vezes por dia, e o
-- upsert do PostgREST (INSERT ... ON CONFLICT DO UPDATE) regrava toda linha que já existe —
-- mesmo idêntica. Nos 4 packs atualizados por último, 94,6% das linhas regravadas eram
-- iguais (de D-2 a D-7: 0 de 9.967 mudaram). Cada regravação é linha nova + linha morta +
-- entrada nos 4 índices quando não é HOT (46% não eram), e depois o autovacuum limpa.
-- O trigger do rollup (128) já ignorava linha sem mudança; só a escrita em si não ignorava.
--
-- O QUE MUDA: o backend chama `upsert_ad_metrics_changed(p_rows)` no lugar do upsert direto.
--   1. INSERT ... ON CONFLICT DO NOTHING — linha nova entra; a existente nem é travada
--      (ON CONFLICT DO UPDATE ... WHERE ainda trava e suja a página de toda linha casada).
--   2. UPDATE só onde alguma coluna enviada (fora updated_at) é DIFERENTE da gravada.
-- As colunas são as CHAVES DO PAYLOAD, como no upsert do PostgREST (que também usa
-- json_populate_recordset): coluna nova enviada pelo backend entra sozinha na escrita e na
-- comparação, sem mexer nesta função. Chave que não é coluna dá o erro nativo
-- ('column "x" of relation "ad_metrics" does not exist'), o mesmo que o PostgREST dava.
--
-- SEGURANÇA: SECURITY INVOKER — mesmas permissões e RLS do upsert direto na tabela
-- (service_role grava; authenticated só a própria linha, pela política ad_metrics_modify_own).
-- EXECUTE só para authenticated e service_role.
--
-- EFEITO ACEITO: `ad_metrics.updated_at` deixa de andar em linha que não mudou (leitor: só o
-- desempate entre cópias na retenção v2/v172, que passa a refletir mudança real). numeric e
-- jsonb comparam por valor (1 × 1.0 igual), como o trigger do rollup.
--
-- Aplicar ANTES do deploy do backend (o backend novo chama a função):
--   psql -v ON_ERROR_STOP=1 -1 -f supabase/migrations/212_refresh_grava_so_o_que_mudou.sql

CREATE OR REPLACE FUNCTION public.upsert_ad_metrics_changed(p_rows jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY INVOKER
    SET search_path TO 'public'
    AS $$
DECLARE
  v_cols     text[];
  v_set      text[];
  v_upd      text[];
  v_inserted int := 0;
  v_updated  int := 0;
BEGIN
  IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' OR jsonb_array_length(p_rows) = 0 THEN
    RETURN jsonb_build_object('inserted', 0, 'updated', 0, 'sent', 0);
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

  EXECUTE format(
    'INSERT INTO public.ad_metrics (%1$s) SELECT %1$s FROM jsonb_populate_recordset(null::public.ad_metrics, $1)
     ON CONFLICT (user_id, pack_id, ad_id, date) DO NOTHING',
    (SELECT string_agg(quote_ident(c), ', ') FROM unnest(v_cols) c))
  USING p_rows;
  GET DIAGNOSTICS v_inserted = ROW_COUNT;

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

  RETURN jsonb_build_object('inserted', v_inserted, 'updated', v_updated, 'sent', jsonb_array_length(p_rows));
END;
$$;

REVOKE ALL ON FUNCTION public.upsert_ad_metrics_changed(jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.upsert_ad_metrics_changed(jsonb) FROM anon;
GRANT EXECUTE ON FUNCTION public.upsert_ad_metrics_changed(jsonb) TO authenticated, service_role;

COMMENT ON FUNCTION public.upsert_ad_metrics_changed(jsonb) IS
  'Upsert do refresh em ad_metrics (212): insere linha nova e só regrava a existente quando alguma coluna enviada (fora updated_at) mudou. Colunas = chaves do payload, como o upsert do PostgREST. SECURITY INVOKER (RLS da tabela).';
