-- Teste da migration 211: o sync da planilha só regrava a linha que mudou.
--
-- COMO RODAR (lab com a 211 aplicada, nunca prod):
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/211_planilha_grava_so_o_que_mudou.test.sql
-- Tudo numa transação que termina em ROLLBACK. Sai com "211 OK" ou na primeira falha.
--
-- Duas partes:
--   B. Bordas sintéticas (B1..B7).
--   A. Diferencial contra a versão da 145 (copiada abaixo como pg_temp.enr_antiga) sobre o
--      maior pack com leads do lab: o estado final das linhas e o retorno têm de ser iguais;
--      só muda quem foi regravado (updated_at) e o campo novo total_rows_changed.
--
-- SABOTAGENS (cada uma tem de falhar na borda indicada):
--   1. Tirar o bloco "AND ( ... IS DISTINCT FROM ... )" do UPDATE        → B1
--   2. Tirar a parte do leadscore desse bloco                            → B2
--   3. Tirar a parte do custom_hist desse bloco                          → B3
--   4. 'total_rows_updated' devolvendo total_rows_changed                → B1
--   5. Tirar "AND (p_pack_id IS NULL OR am.pack_id = p_pack_id)"         → B2
--   6. matched_rows sem o FILTER do pack                                 → B1

\set ON_ERROR_STOP on
\set QUIET on
\pset tuples_only on
\pset format unaligned
BEGIN;
SET LOCAL timezone = 'UTC';

CREATE FUNCTION pg_temp.expect(p_label text, p_got text, p_want text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF p_got IS DISTINCT FROM p_want THEN
    RAISE EXCEPTION E'FALHOU %\n   esperado: %\n   obtido:   %', p_label, p_want, p_got;
  END IF;
END $$;

-- A versão da 145, para o diferencial.
CREATE OR REPLACE FUNCTION pg_temp.enr_antiga(p_user_id uuid, p_updates jsonb, p_pack_id uuid DEFAULT NULL::uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    SET plan_cache_mode TO 'force_custom_plan'
    AS $$
DECLARE
  total_rows_updated int := 0;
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
  -- `id` ({data}-{ad_id}) deixou de ser unico: o mesmo anuncio-dia pode existir
  -- em outro pack. O filtro por pack e o que garante que a planilha do pack A
  -- escreve so na linha do pack A. Sem pack (integracao antiga) escreve em
  -- todas as copias, como sempre escreveu na linha unica.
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
    AND (p_pack_id IS NULL OR am.pack_id = p_pack_id);
  GET DIAGNOSTICS total_rows_updated = ROW_COUNT;

  IF total_ids_sent > 0 THEN
    -- DISTINCT id: com copias por pack, contar linhas contaria o mesmo id 2x.
    SELECT
      count(DISTINCT am_diag.id)::int,
      count(DISTINCT am_diag.id) FILTER (WHERE p_pack_id IS NULL OR am_diag.pack_id = p_pack_id)::int
    INTO existing_count, in_pack_count
    FROM public.ad_metrics am_diag
    WHERE am_diag.user_id = p_user_id AND am_diag.id = ANY(all_ids);
  END IF;

  RETURN jsonb_build_object(
    'total_groups_processed', jsonb_array_length(p_updates),
    'total_rows_updated',     total_rows_updated,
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
      'total_rows_updated',     total_rows_updated,
      'total_ids_sent',         total_ids_sent,
      'ids_not_found_count',    0,
      'ids_out_of_pack_count',  0
    );
END;
$$;

-- ===========================================================================
-- B. Bordas sintéticas
-- ===========================================================================
-- Datas de 2001: o lab real não tem anúncio-dia nelas. updated_at velho e marcado,
-- para "regravou?" = (updated_at = now()).
INSERT INTO public.ad_metrics (user_id, pack_id, ad_id, date, id, leadscore_values, custom_hist, updated_at) VALUES
  ('00000000-0000-0000-0000-000000000211', '00000000-0000-0000-0000-0000000002a1', 'AD211', '2001-01-01', '2001-01-01-AD211', '{1,2}', NULL,              '2001-01-01'),
  ('00000000-0000-0000-0000-000000000211', '00000000-0000-0000-0000-0000000002b1', 'AD211', '2001-01-01', '2001-01-01-AD211', '{1,2}', NULL,              '2001-01-01'),
  ('00000000-0000-0000-0000-000000000211', '00000000-0000-0000-0000-0000000002a1', 'AD211', '2001-01-02', '2001-01-02-AD211', '{5}',   '{"m":{"a":1}}', '2001-01-01'),
  ('00000000-0000-0000-0000-000000000211', '00000000-0000-0000-0000-0000000002a1', 'AD211', '2001-01-03', '2001-01-03-AD211', NULL,    NULL,              '2001-01-01');

CREATE FUNCTION pg_temp.enr(p_updates text, p_pack text DEFAULT '00000000-0000-0000-0000-0000000002a1') RETURNS jsonb
LANGUAGE sql AS $$
  select public.batch_update_ad_metrics_enrichment('00000000-0000-0000-0000-000000000211', p_updates::jsonb, p_pack::uuid)
$$;
CREATE FUNCTION pg_temp.regravadas() RETURNS text LANGUAGE sql AS $$
  select coalesce(string_agg(date::text || '/' || right(pack_id::text, 2), ',' order by date, pack_id), '')
  from public.ad_metrics where user_id = '00000000-0000-0000-0000-000000000211' and updated_at = now()
$$;
CREATE FUNCTION pg_temp.par(r jsonb) RETURNS text LANGUAGE sql AS $$
  select (r->>'total_rows_updated') || '/' || (r->>'total_rows_changed')
$$;

-- B1: valor igual ao gravado (e {} contra NULL) → casou 1, regravou 0.
SELECT pg_temp.expect('B1.igual-nao-regrava', pg_temp.par(pg_temp.enr('[{"ids":["2001-01-01-AD211"],"leadscore_values":[1,2],"custom_hist":{}}]')), '1/0');
SELECT pg_temp.expect('B1.updated_at-parado', pg_temp.regravadas(), '');

-- B2: leadscore mudou → regrava só a linha do pack A; a cópia do pack B fica.
SELECT pg_temp.expect('B2.leadscore-mudou', pg_temp.par(pg_temp.enr('[{"ids":["2001-01-01-AD211"],"leadscore_values":[1,2,3]}]')), '1/1');
SELECT pg_temp.expect('B2.so-pack-a', pg_temp.regravadas(), '2001-01-01/a1');
SELECT pg_temp.expect('B2.pack-b-intacto', (select leadscore_values::text from public.ad_metrics where id = '2001-01-01-AD211' and pack_id = '00000000-0000-0000-0000-0000000002b1'), '{1,2}');

-- B3: só o custom_hist mudou (leadscore igual) → regrava.
SELECT pg_temp.expect('B3.custom-mudou', pg_temp.par(pg_temp.enr('[{"ids":["2001-01-02-AD211"],"leadscore_values":[5],"custom_hist":{"m":{"a":2}}}]')), '1/1');
SELECT pg_temp.expect('B3.valor', (select custom_hist::text from public.ad_metrics where id = '2001-01-02-AD211'), '{"m": {"a": 2}}');

-- B4: custom_hist {} sobre valor gravado → limpa (NULL), conta como mudança.
SELECT pg_temp.expect('B4.limpa-custom', pg_temp.par(pg_temp.enr('[{"ids":["2001-01-02-AD211"],"leadscore_values":[5],"custom_hist":{}}]')), '1/1');
SELECT pg_temp.expect('B4.valor', (select coalesce(custom_hist::text, 'NULL') from public.ad_metrics where id = '2001-01-02-AD211'), 'NULL');

-- B5: item sem leadscore e sem custom_hist → casa, não regrava.
SELECT pg_temp.expect('B5.item-vazio', pg_temp.par(pg_temp.enr('[{"ids":["2001-01-03-AD211"]}]')), '1/0');

-- B6: mesma grandeza com outra escala (1.0 × 1) → igual, não regrava (como o trigger do rollup).
SELECT pg_temp.expect('B6.escala', pg_temp.par(pg_temp.enr('[{"ids":["2001-01-01-AD211"],"leadscore_values":[1.0,2.0,3.0]}]')), '1/0');

-- B7: sem pack → todas as cópias do id; casadas 2, regrava as 2 (as duas mudam).
SELECT pg_temp.expect('B7.sem-pack', pg_temp.par(pg_temp.enr('[{"ids":["2001-01-01-AD211"],"leadscore_values":[9]}]', NULL)), '2/2');

DELETE FROM public.ad_metrics WHERE user_id = '00000000-0000-0000-0000-000000000211';

-- ===========================================================================
-- A. Diferencial contra a 145 no maior pack com leads do lab
-- ===========================================================================
SELECT user_id AS a_user, pack_id AS a_pack
FROM public.ad_metrics WHERE leadscore_values IS NOT NULL
GROUP BY 1, 2 ORDER BY count(*) DESC, 2 LIMIT 1 \gset

-- Pedido = toda linha com lead do pack, um item por linha (o sync manda o histórico
-- inteiro). Em 1 a cada 20: leadscore ganha um valor; em 1 a cada 30: custom_hist novo.
-- Mais 30 ids de outro pack do mesmo dono e 30 inexistentes.
CREATE TEMP TABLE t_pedido AS
WITH linhas AS (
  SELECT id, leadscore_values, custom_hist, row_number() OVER (ORDER BY id) AS n
  FROM public.ad_metrics
  WHERE user_id = :'a_user' AND pack_id = :'a_pack' AND leadscore_values IS NOT NULL
)
SELECT jsonb_agg(jsonb_build_object(
         'ids', jsonb_build_array(id),
         'leadscore_values', to_jsonb(CASE WHEN n % 20 = 0 THEN leadscore_values || 77::numeric ELSE leadscore_values END),
         'custom_hist', CASE WHEN n % 30 = 0 THEN '{"m":{"x":1}}'::jsonb ELSE coalesce(custom_hist, '{}'::jsonb) END))
       || coalesce((SELECT jsonb_agg(jsonb_build_object('ids', jsonb_build_array(o.id), 'leadscore_values', '[1]'::jsonb))
                    FROM (SELECT id FROM public.ad_metrics
                          WHERE user_id = :'a_user' AND pack_id <> :'a_pack' AND leadscore_values IS NOT NULL
                            AND id NOT IN (SELECT id FROM linhas) ORDER BY id LIMIT 30) o), '[]'::jsonb)
       || (SELECT jsonb_agg(jsonb_build_object('ids', jsonb_build_array('1999-01-01-x' || g), 'leadscore_values', '[1]'::jsonb))
           FROM generate_series(1, 30) g) AS p,
       count(*) FILTER (WHERE n % 20 = 0 OR n % 30 = 0) AS mudam,
       count(*) AS total
FROM linhas;

SELECT p AS a_p, mudam AS a_mudam, total AS a_total FROM t_pedido \gset
SELECT pg_temp.expect('A0.pack-grande', (:a_total > 1000)::text, 'true');

CREATE FUNCTION pg_temp.estado(p_user uuid) RETURNS text LANGUAGE sql AS $$
  select md5(string_agg(id || '|' || pack_id || '|' || coalesce(leadscore_values::text, '-') || '|' || coalesce(custom_hist::text, '-'),
                        ',' order by id, pack_id))
  from public.ad_metrics where user_id = p_user
$$;

-- Com pack e sem pack: estado final e retorno iguais aos da 145.
SAVEPOINT s1;
SELECT pg_temp.enr_antiga(:'a_user', :'a_p', :'a_pack') - 'total_rows_changed' AS r_old, pg_temp.estado(:'a_user') AS e_old \gset
ROLLBACK TO SAVEPOINT s1;
SELECT public.batch_update_ad_metrics_enrichment(:'a_user', :'a_p', :'a_pack') AS r_new, pg_temp.estado(:'a_user') AS e_new \gset
SELECT pg_temp.expect('A1.estado-igual', :'e_new', :'e_old');
SELECT pg_temp.expect('A2.retorno-igual', (:'r_new'::jsonb - 'total_rows_changed')::text, (:'r_old'::jsonb)::text);
SELECT pg_temp.expect('A3.regravou-so-o-que-mudou', (:'r_new'::jsonb->>'total_rows_changed'), :'a_mudam'::text);
SELECT pg_temp.expect('A4.updated_at-so-nas-mudadas',
  (select count(*)::text from public.ad_metrics where user_id = :'a_user' and updated_at = now()), :'a_mudam'::text);
ROLLBACK TO SAVEPOINT s1;

SELECT pg_temp.enr_antiga(:'a_user', :'a_p', NULL) AS r_old, pg_temp.estado(:'a_user') AS e_old \gset
ROLLBACK TO SAVEPOINT s1;
SELECT public.batch_update_ad_metrics_enrichment(:'a_user', :'a_p', NULL) AS r_new, pg_temp.estado(:'a_user') AS e_new \gset
SELECT pg_temp.expect('A5.sem-pack-estado-igual', :'e_new', :'e_old');
SELECT pg_temp.expect('A6.sem-pack-retorno-igual', (:'r_new'::jsonb - 'total_rows_changed')::text, (:'r_old'::jsonb)::text);

\echo '211 OK — diferencial em' :a_total 'linhas,' :a_mudam 'regravadas'
ROLLBACK;
