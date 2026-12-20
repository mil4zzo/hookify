-- Teste da migration 212: o refresh só regrava em ad_metrics a linha nova ou a que mudou.
--
-- COMO RODAR (lab com a 212 aplicada COMO postgres, nunca prod):
--   PGOPTIONS='-c role=postgres' psql -d hookify_lab -X -v ON_ERROR_STOP=1 -1 -f supabase/migrations/212_refresh_grava_so_o_que_mudou.sql
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/212_refresh_grava_so_o_que_mudou.test.sql
-- Tudo numa transação que termina em ROLLBACK. Sai com "212 OK" ou na primeira falha.
--
-- Duas partes:
--   B. Bordas sintéticas (B1..B10), inclusive: mudar CADA coluna que o backend manda, uma
--      por vez, tem de regravar (a comparação não pode esquecer coluna).
--   A. Diferencial contra o upsert do PostgREST (INSERT ... ON CONFLICT DO UPDATE de todas
--      as colunas do payload, emulado em pg_temp.upsert_antigo) nos 8 dias mais recentes do
--      maior pack do lab: estado final de ad_metrics e do rollup iguais; só muda quem é
--      regravado (updated_at). Mostra o WAL dos dois caminhos.
--
-- SABOTAGENS (cada uma tem de falhar na borda indicada):
--   1. Tirar "AND ROW(%3$s) IS DISTINCT FROM ROW(%4$s)" do UPDATE              → B1
--      (a linha recém-inserida seria regravada na hora: 1/1)
--   2. Comparar só a primeira coluna (v_set[1:1] no %3/%4)                     → B3
--   3. Não regravar updated_at (v_upd := v_set)                                 → B3
--   4. INSERT que não insere ("WHERE false" no SELECT do INSERT)               → B1
--   5. Tirar "am.pack_id = n.pack_id" do WHERE do UPDATE                        → B6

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

-- O caminho de antes: o upsert do PostgREST com on_conflict=user_id,pack_id,ad_id,date
-- (json_populate_recordset + DO UPDATE SET de toda coluna do payload).
CREATE FUNCTION pg_temp.upsert_antigo(p jsonb) RETURNS void LANGUAGE plpgsql AS $$
DECLARE v_cols text[];
BEGIN
  SELECT array_agg(k ORDER BY k) INTO v_cols FROM jsonb_object_keys(p->0) k;
  EXECUTE format(
    'INSERT INTO public.ad_metrics (%1$s) SELECT %1$s FROM jsonb_populate_recordset(null::public.ad_metrics, $1)
     ON CONFLICT (user_id, pack_id, ad_id, date) DO UPDATE SET %2$s',
    (SELECT string_agg(quote_ident(c), ', ') FROM unnest(v_cols) c),
    (SELECT string_agg(format('%1$I = EXCLUDED.%1$I', c), ', ') FROM unnest(v_cols) c))
  USING p;
END $$;

CREATE FUNCTION pg_temp.up(p jsonb) RETURNS text LANGUAGE sql AS $$
  select r->>'inserted' || '/' || (r->>'updated') from public.upsert_ad_metrics_changed(p) r
$$;

-- As chaves que o backend manda (supabase_repo.upsert_ad_metrics), todas preenchidas.
CREATE FUNCTION pg_temp.linha(p_pack text, p_date text, p_stamp text DEFAULT '2030-01-01T00:00:00+00:00') RETURNS jsonb
LANGUAGE sql AS $$
  select jsonb_build_object(
    'id', p_date || '-AD212', 'user_id', '00000000-0000-0000-0000-000000000212',
    'pack_id', p_pack, 'ad_id', 'AD212', 'date', p_date,
    'account_id', 'act_1', 'campaign_id', 'c1', 'campaign_name', 'Camp', 'adset_id', 's1',
    'adset_name', 'Conj', 'ad_name', 'Anuncio', 'clicks', 10, 'impressions', 1000,
    'inline_link_clicks', 8, 'reach', 900, 'video_total_plays', 500, 'video_total_thruplays', 100,
    'video_watched_p50', 200, 'video_watched_p75', 150, 'spend', 12.34, 'cpm', 12.34, 'ctr', 1.0,
    'frequency', 1.11, 'website_ctr', 0.8,
    'actions', '[{"action_type":"landing_page_view","value":"5"}]'::jsonb,
    'conversions', '[{"action_type":"offsite_conversion.fb_pixel_lead","value":"2"}]'::jsonb,
    'cost_per_conversion', '[{"action_type":"offsite_conversion.fb_pixel_lead","value":"6.17"}]'::jsonb,
    'video_play_curve_actions', '[100, 40, 30]'::jsonb,
    'hook_rate', 0.3, 'scroll_stop_rate', 0.4, 'hold_rate', 0.66, 'connect_rate', 0.625,
    'lpv', 5, 'profile_ctr', 0.1, 'updated_at', p_stamp)
$$;

CREATE FUNCTION pg_temp.carimbo(p_date text, p_pack text DEFAULT '00000000-0000-0000-0000-0000000002a2') RETURNS text
LANGUAGE sql AS $$
  select updated_at::text from public.ad_metrics
  where user_id = '00000000-0000-0000-0000-000000000212' and pack_id = p_pack::uuid and ad_id = 'AD212' and date = p_date::date
$$;

\set PA '00000000-0000-0000-0000-0000000002a2'
\set PB '00000000-0000-0000-0000-0000000002b2'

-- ===========================================================================
-- B. Bordas sintéticas (datas de 2001: o lab real não tem anúncio-dia nelas)
-- ===========================================================================

-- B1: linha nova entra; o que não veio no payload fica no default.
SELECT pg_temp.expect('B1.nova', pg_temp.up(jsonb_build_array(pg_temp.linha(:'PA', '2001-01-01'))), '1/0');
SELECT pg_temp.expect('B1.gravou', (select spend::text || '|' || (created_at is not null) || '|' || coalesce(leadscore_values::text, 'NULL')
  from public.ad_metrics where user_id = '00000000-0000-0000-0000-000000000212' and date = '2001-01-01'), '12.34|true|NULL');

-- B2: o mesmo payload de novo (carimbo novo) → nada a gravar; updated_at parado.
SELECT pg_temp.expect('B2.igual-nao-regrava',
  pg_temp.up(jsonb_build_array(pg_temp.linha(:'PA', '2001-01-01', '2031-01-01T00:00:00+00:00'))), '0/0');
SELECT pg_temp.expect('B2.carimbo-parado', pg_temp.carimbo('2001-01-01'), '2030-01-01 00:00:00+00');

-- B3: mudar CADA coluna enviada, uma por vez → regrava, grava o valor novo e o carimbo.
DO $$
DECLARE
  k text; base jsonb := pg_temp.linha('00000000-0000-0000-0000-0000000002a2', '2001-01-01');
  novo jsonb; v jsonb; got jsonb; n int := 0;
BEGIN
  FOR k IN SELECT jsonb_object_keys(base) EXCEPT SELECT unnest(ARRAY['user_id','pack_id','ad_id','date','updated_at']) LOOP
    v := CASE jsonb_typeof(base->k)
           WHEN 'number' THEN to_jsonb((base->>k)::numeric + 1)
           WHEN 'string' THEN to_jsonb(base->>k || 'x')
           ELSE (base->k) || '[7]'::jsonb END;
    n := n + 1;
    novo := jsonb_set(base, ARRAY[k], v) || jsonb_build_object('updated_at', format('2040-01-%s', lpad(n::text, 2, '0')));
    PERFORM pg_temp.expect('B3.coluna-' || k, pg_temp.up(jsonb_build_array(novo)), '0/1');
    SELECT to_jsonb(am) INTO got FROM public.ad_metrics am
      WHERE user_id = '00000000-0000-0000-0000-000000000212' AND pack_id = '00000000-0000-0000-0000-0000000002a2' AND date = '2001-01-01';
    PERFORM pg_temp.expect('B3.valor-' || k, (got->k)::text, v::text);
    PERFORM pg_temp.expect('B3.carimbo-' || k, (got->>'updated_at')::timestamptz::date::text, format('2040-01-%s', lpad(n::text, 2, '0')));
    base := novo;   -- próxima volta parte do gravado
  END LOOP;
  PERFORM pg_temp.expect('B3.cobriu-30-colunas', n::text, '30');
END $$;

-- B4: mesma grandeza com outra escala (1 × 1.0) e jsonb com outra ordem de chave → igual.
SELECT pg_temp.expect('B4.setup', pg_temp.up(jsonb_build_array(pg_temp.linha(:'PA', '2001-01-02'))), '1/0');
SELECT pg_temp.expect('B4.escala-e-ordem', pg_temp.up(jsonb_build_array(
  pg_temp.linha(:'PA', '2001-01-02', '2031-01-01') || '{"ctr": 1.000, "spend": 12.340, "actions": [{"value":"5","action_type":"landing_page_view"}]}'::jsonb)), '0/0');

-- B5: leadscore/custom_hist (da planilha, fora do payload) sobrevivem a uma regravação.
UPDATE public.ad_metrics SET leadscore_values = '{7,8}', custom_hist = '{"m":{"a":1}}'
 WHERE user_id = '00000000-0000-0000-0000-000000000212' AND date = '2001-01-02';
SELECT pg_temp.expect('B5.regrava', pg_temp.up(jsonb_build_array(pg_temp.linha(:'PA', '2001-01-02') || '{"spend": 99}'::jsonb)), '0/1');
SELECT pg_temp.expect('B5.planilha-intacta', (select leadscore_values::text || '|' || custom_hist::text || '|' || spend
  from public.ad_metrics where user_id = '00000000-0000-0000-0000-000000000212' and date = '2001-01-02'), '{7,8}|{"m": {"a": 1}}|99');

-- B6: o mesmo anúncio-dia em outro pack não é tocado.
SELECT pg_temp.expect('B6.setup-b', pg_temp.up(jsonb_build_array(pg_temp.linha(:'PB', '2001-01-03', '2030-01-01'))), '1/0');
SELECT pg_temp.expect('B6.setup-a', pg_temp.up(jsonb_build_array(pg_temp.linha(:'PA', '2001-01-03', '2030-01-01'))), '1/0');
SELECT pg_temp.expect('B6.so-pack-a', pg_temp.up(jsonb_build_array(pg_temp.linha(:'PA', '2001-01-03', '2032-01-01') || '{"spend": 1}'::jsonb)), '0/1');
SELECT pg_temp.expect('B6.pack-b-intacto', (select spend::text || '|' || updated_at::date from public.ad_metrics
  where user_id = '00000000-0000-0000-0000-000000000212' and pack_id = :'PB' and date = '2001-01-03'), '12.34|2030-01-01');

-- B7: NULL → valor e valor → NULL contam como mudança.
SELECT pg_temp.expect('B7.valor-para-null', pg_temp.up(jsonb_build_array(pg_temp.linha(:'PA', '2001-01-03') || '{"campaign_name": null}'::jsonb)), '0/1');
SELECT pg_temp.expect('B7.null-para-valor', pg_temp.up(jsonb_build_array(pg_temp.linha(:'PA', '2001-01-03'))), '0/1');

-- B8: chave que não é coluna → o erro nativo undefined_column, que cita a coluna (o lab
-- responde em português; produção em inglês, "does not exist", que o backend reconhece).
DO $$ BEGIN
  PERFORM public.upsert_ad_metrics_changed(jsonb_build_array(pg_temp.linha('00000000-0000-0000-0000-0000000002a2', '2001-01-04') || '{"coluna_x": 1}'::jsonb));
  PERFORM pg_temp.expect('B8.coluna-inexistente', 'passou', 'erro');
EXCEPTION WHEN undefined_column THEN
  PERFORM pg_temp.expect('B8.mensagem', (SQLERRM LIKE '%coluna_x%')::text, 'true');
END $$;

-- B9: sem chave da linha → recusa; vazio → nada.
DO $$ BEGIN
  PERFORM public.upsert_ad_metrics_changed(jsonb_build_array(pg_temp.linha('00000000-0000-0000-0000-0000000002a2', '2001-01-04') - 'pack_id'));
  PERFORM pg_temp.expect('B9.sem-chave', 'passou', 'erro');
EXCEPTION WHEN raise_exception THEN NULL;
END $$;
SELECT pg_temp.expect('B9.vazio', pg_temp.up('[]'), '0/0');

-- B10: quem executa — authenticated e service_role sim; anon e PUBLIC não.
SELECT pg_temp.expect('B10.grants',
  has_function_privilege('authenticated', 'public.upsert_ad_metrics_changed(jsonb)', 'execute') || '|' ||
  has_function_privilege('service_role', 'public.upsert_ad_metrics_changed(jsonb)', 'execute') || '|' ||
  has_function_privilege('anon', 'public.upsert_ad_metrics_changed(jsonb)', 'execute') || '|' ||
  (select coalesce(bool_or(a.grantee = 0), false) from pg_proc p, aclexplode(p.proacl) a
    where p.oid = 'public.upsert_ad_metrics_changed(jsonb)'::regprocedure),
  'true|true|false|false');

DELETE FROM public.ad_metrics WHERE user_id = '00000000-0000-0000-0000-000000000212';

-- ===========================================================================
-- A. Diferencial contra o upsert do PostgREST no maior pack do lab
-- ===========================================================================
SELECT user_id AS a_user, pack_id AS a_pack FROM public.ad_metrics
GROUP BY 1, 2 ORDER BY count(*) DESC, 2 LIMIT 1 \gset

-- Payload = o que o refresh reenviaria: os 8 dias mais recentes do pack, com as chaves do
-- backend. 1 a cada 20 com spend novo; 1 a cada 25 com actions novo; mais 30 linhas novas
-- (dia seguinte ao último). Carimbo novo em todas.
CREATE TEMP TABLE t_p AS
WITH dias AS (
  SELECT DISTINCT date FROM public.ad_metrics WHERE user_id = :'a_user' AND pack_id = :'a_pack'
  ORDER BY date DESC LIMIT 8
), base AS (
  SELECT to_jsonb(am) - ARRAY['created_at', 'leadscore_values', 'custom_hist'] || '{"updated_at": "2030-01-01T00:00:00+00:00"}'::jsonb AS j,
         row_number() OVER (ORDER BY am.ad_id, am.date) AS n
  FROM public.ad_metrics am JOIN dias d USING (date)
  WHERE am.user_id = :'a_user' AND am.pack_id = :'a_pack'
), mut AS (
  SELECT CASE WHEN n % 20 = 0 THEN jsonb_set(j, '{spend}', to_jsonb(coalesce((j->>'spend')::numeric, 0) + 1)) ELSE j END
         || CASE WHEN n % 25 = 0 THEN jsonb_build_object('actions', coalesce(j->'actions', '[]') || '[{"action_type":"x","value":"1"}]') ELSE '{}' END AS j,
         (n % 20 = 0 OR n % 25 = 0) AS muda, n
  FROM base
), novas AS (
  -- um por anúncio: o mesmo anúncio-dia duas vezes no lote faria o upsert antigo falhar.
  SELECT DISTINCT ON (j->>'ad_id')
         j || jsonb_build_object('date', (select max(date) + 1 from dias)::text,
                                 'id', (select max(date) + 1 from dias)::text || '-' || (j->>'ad_id')) AS j
  FROM mut ORDER BY j->>'ad_id', n LIMIT 30
)
SELECT (SELECT jsonb_agg(j ORDER BY n) FROM mut) || (SELECT jsonb_agg(j) FROM novas) AS p,
       (SELECT count(*) FILTER (WHERE muda) FROM mut) AS mudam,
       (SELECT count(*) FROM mut) AS total,
       (SELECT count(*) FROM novas) AS novas;
SELECT p AS a_p, mudam AS a_mudam, total AS a_total, novas AS a_novas FROM t_p \gset
SELECT pg_temp.expect('A0.novas', :'a_novas', '30');
SELECT pg_temp.expect('A0.pack-grande', (:a_total > 500)::text, 'true');

CREATE FUNCTION pg_temp.estado(p_user uuid, p_pack uuid) RETURNS text LANGUAGE sql AS $$
  select md5(string_agg((to_jsonb(am) - 'updated_at')::text, ',' order by ad_id, date))
  from public.ad_metrics am where user_id = p_user and pack_id = p_pack
$$;
-- conv_key_ids pelo NOME da chave: chave nova ganha id de sequência, e sequência não
-- volta no ROLLBACK TO — o mesmo "x" teria id diferente nos dois caminhos.
CREATE FUNCTION pg_temp.rollup(p_user uuid) RETURNS text LANGUAGE sql AS $$
  select md5(string_agg(j::text, ',' order by j::text))
  from (
    select to_jsonb(r) || jsonb_build_object('conv_key_ids',
             (select jsonb_agg(ck.key order by u.o) from unnest(r.conv_key_ids) with ordinality u(id, o)
              join public.conversion_keys ck on ck.id = u.id)) as j
    from public.ad_performance_daily r where user_id = p_user
  ) s
$$;

SAVEPOINT s1;
SELECT pg_current_wal_insert_lsn() AS w0 \gset
SELECT pg_temp.upsert_antigo(:'a_p');
SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(), :'w0') AS wal_old,
       pg_temp.estado(:'a_user', :'a_pack') AS e_old, pg_temp.rollup(:'a_user') AS r_old,
       (select count(*) from public.ad_metrics where user_id = :'a_user' and updated_at = '2030-01-01') AS c_old \gset
ROLLBACK TO SAVEPOINT s1;

SELECT pg_current_wal_insert_lsn() AS w0 \gset
SELECT public.upsert_ad_metrics_changed(:'a_p') AS res \gset
SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(), :'w0') AS wal_new,
       pg_temp.estado(:'a_user', :'a_pack') AS e_new, pg_temp.rollup(:'a_user') AS r_new,
       (select count(*) from public.ad_metrics where user_id = :'a_user' and updated_at = '2030-01-01') AS c_new \gset

SELECT pg_temp.expect('A1.estado-igual', :'e_new', :'e_old');
SELECT pg_temp.expect('A2.rollup-igual', :'r_new', :'r_old');
SELECT pg_temp.expect('A3.retorno', (:'res'::jsonb)::text,
  -- 220: "renamed" 0 — sem renomeação no payload, o passo 0 não escreve nada.
  jsonb_build_object('inserted', :a_novas, 'updated', :a_mudam, 'renamed', 0, 'sent', :a_total + :a_novas)::text);
SELECT pg_temp.expect('A4.carimbo-antigo-em-todas', :'c_old', (:a_total + :a_novas)::text);
SELECT pg_temp.expect('A5.carimbo-novo-so-nas-mudadas', :'c_new', (:a_mudam + :a_novas)::text);

\echo '212 OK — diferencial em' :a_total 'linhas (' :a_mudam 'mudadas + 30 novas); WAL antigo' :wal_old 'bytes, novo' :wal_new 'bytes'
ROLLBACK;
