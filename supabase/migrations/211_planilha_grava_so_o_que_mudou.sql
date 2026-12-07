-- 211 — O sync da planilha grava só a linha cujo leadscore/coluna vinculada mudou.
--
-- ACHADO (pg_stat_statements desde 16/09, medido em 06/12): `batch_update_ad_metrics_enrichment`
-- é a escrita mais cara do app: ~16 mil chamadas, ~3.000 s, ~5,6 mil páginas, 85 páginas
-- sujas e ~350 KB de WAL POR CHAMADA. O sync manda a planilha inteira toda vez (histórico
-- completo), e a função regravava toda linha casada — mesmo com o valor idêntico. Cada
-- regravação no Postgres é uma linha nova + linha morta + entrada nova nos 4 índices de
-- ad_metrics (a tabela não tem folga para HOT), e depois o autovacuum limpa. Dia antigo de
-- lead quase nunca muda: quase tudo isso era trabalho sem efeito. O trigger do rollup já
-- ignorava linha sem mudança (128); só a escrita em si não ignorava.
--
-- O QUE MUDA: o UPDATE só pega a linha cujo valor novo é DIFERENTE do gravado
-- (`IS DISTINCT FROM`, a mesma comparação do trigger do rollup). O contrato de retorno
-- fica igual: `total_rows_updated` continua sendo "linhas casadas" (o desfecho do sync —
-- sucesso × "nenhuma linha casou" — depende disso; casar e já estar igual é sucesso).
-- Novo: `total_rows_changed`, as linhas de fato regravadas.
--
-- EFEITO ACEITO: `ad_metrics.updated_at` deixa de andar em linha que não mudou. Leitores:
-- só o desempate entre cópias do mesmo anúncio-dia na retenção (v2/v172), que passa a
-- refletir mudança real. numeric com escala diferente e mesmo valor (1 × 1.0) conta como
-- igual e não regrava — igual ao trigger do rollup.
--
-- Aplicar: psql -v ON_ERROR_STOP=1 -1 -f (é só CREATE OR REPLACE). Ordem com o deploy
-- indiferente: o backend lê `total_rows_changed` só se vier.

CREATE OR REPLACE FUNCTION public.batch_update_ad_metrics_enrichment(p_user_id uuid, p_updates jsonb, p_pack_id uuid DEFAULT NULL::uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    SET plan_cache_mode TO 'force_custom_plan'
    AS $$
DECLARE
  total_rows_changed int := 0;
  matched_rows       int := 0;
  total_ids_sent     int := 0;
  existing_count     int := 0;
  in_pack_count      int := 0;
  all_ids            text[];
BEGIN
  IF auth.uid() IS NOT NULL AND auth.uid() <> p_user_id THEN
    RAISE EXCEPTION 'Forbidden: p_user_id must match auth.uid()';
  END IF;

  SELECT array_agg(id_val)
  INTO all_ids
  FROM jsonb_array_elements(p_updates) AS item,
  LATERAL jsonb_array_elements_text(item->'ids') AS id_val;

  total_ids_sent := coalesce(array_length(all_ids, 1), 0);

  WITH expanded AS (
    SELECT
      id_val AS id,
      CASE
        WHEN item ? 'leadscore_values'
          AND item->'leadscore_values' IS NOT NULL
          AND item->'leadscore_values' != 'null'::jsonb
          AND jsonb_array_length(item->'leadscore_values') > 0
        THEN ARRAY(
          SELECT v::numeric
          FROM jsonb_array_elements(item->'leadscore_values') AS v
        )
        ELSE NULL
      END AS leadscore_vals,
      (item ? 'custom_hist' AND jsonb_typeof(item->'custom_hist') = 'object') AS has_custom,
      CASE
        WHEN item ? 'custom_hist' AND jsonb_typeof(item->'custom_hist') = 'object'
        THEN nullif(item->'custom_hist', '{}'::jsonb)
        ELSE NULL
      END AS custom_hist_val
    FROM jsonb_array_elements(p_updates) AS item,
    LATERAL jsonb_array_elements_text(item->'ids') AS id_val
  )
  -- `id` ({data}-{ad_id}) não é único: o mesmo anúncio-dia pode existir em outro pack.
  -- O filtro por pack garante que a planilha do pack A escreve só na linha do pack A.
  UPDATE public.ad_metrics am
  SET
    leadscore_values = CASE
      WHEN e.leadscore_vals IS NOT NULL THEN e.leadscore_vals
      ELSE am.leadscore_values
    END,
    custom_hist = CASE
      WHEN e.has_custom THEN e.custom_hist_val
      ELSE am.custom_hist
    END,
    updated_at = now()
  FROM expanded e
  WHERE am.id = e.id
    AND am.user_id = p_user_id
    AND (p_pack_id IS NULL OR am.pack_id = p_pack_id)
    -- 211: só o que muda. Igual ao gravado = nada a escrever.
    AND (
      (e.leadscore_vals IS NOT NULL AND am.leadscore_values IS DISTINCT FROM e.leadscore_vals)
      OR (e.has_custom AND am.custom_hist IS DISTINCT FROM e.custom_hist_val)
    );
  GET DIAGNOSTICS total_rows_changed = ROW_COUNT;

  IF total_ids_sent > 0 THEN
    -- DISTINCT id: com cópias por pack, contar linhas contaria o mesmo id 2x.
    -- matched_rows = linhas casadas (o ROW_COUNT de antes da 211), mudadas ou não.
    SELECT
      count(DISTINCT am_diag.id)::int,
      count(DISTINCT am_diag.id) FILTER (WHERE p_pack_id IS NULL OR am_diag.pack_id = p_pack_id)::int,
      count(*) FILTER (WHERE p_pack_id IS NULL OR am_diag.pack_id = p_pack_id)::int
    INTO existing_count, in_pack_count, matched_rows
    FROM public.ad_metrics am_diag
    WHERE am_diag.user_id = p_user_id AND am_diag.id = ANY(all_ids);
  END IF;

  RETURN jsonb_build_object(
    'total_groups_processed', jsonb_array_length(p_updates),
    'total_rows_updated',     matched_rows,
    'total_rows_changed',     total_rows_changed,
    'total_ids_sent',         total_ids_sent,
    'ids_not_found_count',    greatest(0, total_ids_sent - existing_count),
    'ids_out_of_pack_count',  greatest(0, existing_count - in_pack_count),
    'status',                 'success'
  );
EXCEPTION
  WHEN OTHERS THEN
    IF SQLERRM LIKE 'Forbidden: p_user_id%' THEN RAISE; END IF;
    RETURN jsonb_build_object(
      'status',                 'error',
      'error_message',          SQLERRM,
      'total_groups_processed', jsonb_array_length(p_updates),
      'total_rows_updated',     0,
      'total_rows_changed',     total_rows_changed,
      'total_ids_sent',         total_ids_sent,
      'ids_not_found_count',    0,
      'ids_out_of_pack_count',  0
    );
END;
$$;
COMMENT ON FUNCTION public.batch_update_ad_metrics_enrichment(uuid, jsonb, uuid) IS
  'Atualiza leadscore_values e custom_hist de ad_metrics em lote (planilha), na LINHA DO PACK (145). Desde a 211 só regrava a linha cujo valor mudou; total_rows_updated = linhas casadas, total_rows_changed = regravadas.';
