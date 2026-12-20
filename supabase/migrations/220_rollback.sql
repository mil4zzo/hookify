-- Rollback da 220: volta upsert_ad_metrics_changed ao corpo da 212 (sem propagar renomeação).
-- Aplicar com: psql -v ON_ERROR_STOP=1 -1 -f supabase/migrations/220_rollback.sql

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
