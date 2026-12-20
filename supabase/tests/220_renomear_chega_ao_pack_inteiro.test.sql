-- Teste da migration 220: renomear no Meta chega a TODOS os dias do anúncio no pack do refresh.
--
-- COMO RODAR (lab com a 220 aplicada COMO postgres, nunca prod):
--   PGOPTIONS='-c role=postgres' psql -d hookify_lab -X -v ON_ERROR_STOP=1 -1 -f supabase/migrations/220_renomear_chega_ao_pack_inteiro.sql
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/220_renomear_chega_ao_pack_inteiro.test.sql
--   (e o da 212 continua valendo: supabase/tests/212_refresh_grava_so_o_que_mudou.test.sql)
-- Tudo numa transação que termina em ROLLBACK. Sai com "220 OK" ou na primeira falha.
--
-- SABOTAGENS (cada uma tem de falhar na borda indicada):
--   1. Tirar o passo 0 inteiro (IF cardinality(v_names) ...)                   → R1
--   2. Tirar "am.pack_id = ren.pack_id" do UPDATE do passo 0                    → R1
--   3. Tirar o "NOT EXISTS (... p.date = am.date)" do UPDATE do passo 0         → R1
--   4. Trocar coalesce(nullif(n.x,''), g.x) por n.x nos DOIS lugares (%2 e %5)  → R4
--   5. "ORDER BY am.date DESC" → "ASC" na sonda                                  → R11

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

\set U '00000000-0000-0000-0000-000000000220'
\set PA '00000000-0000-0000-0000-0000000022a0'
\set PB '00000000-0000-0000-0000-0000000022b0'

-- Linha mínima do refresh (as colunas de nome + uma métrica).
CREATE FUNCTION pg_temp.l(p_pack text, p_ad text, p_date text, p_camp text, p_ad_name text,
                          p_stamp text DEFAULT '2030-01-01T00:00:00+00:00', p_spend numeric DEFAULT 10) RETURNS jsonb
LANGUAGE sql AS $$
  select jsonb_build_object('id', p_date || '-' || p_ad, 'user_id', '00000000-0000-0000-0000-000000000220',
    'pack_id', p_pack, 'ad_id', p_ad, 'date', p_date, 'campaign_id', 'c1', 'campaign_name', p_camp,
    'adset_id', 's1', 'adset_name', 'Conj', 'ad_name', p_ad_name, 'spend', p_spend, 'impressions', 100,
    'updated_at', p_stamp)
$$;
CREATE FUNCTION pg_temp.up(p jsonb) RETURNS text LANGUAGE sql AS $$
  select r->>'inserted' || '/' || (r->>'updated') || '/' || (r->>'renamed') from public.upsert_ad_metrics_changed(p) r
$$;
-- "data:campanha|anuncio|carimbo" de cada dia do anúncio no pack, em ordem.
CREATE FUNCTION pg_temp.dias(p_pack text, p_ad text) RETURNS text LANGUAGE sql AS $$
  select string_agg(to_char(date, 'DD') || ':' || campaign_name || '|' || ad_name || '|' || to_char(updated_at, 'YYYY'), ' ' order by date)
  from public.ad_metrics where user_id = '00000000-0000-0000-0000-000000000220' and pack_id = p_pack::uuid and ad_id = p_ad
$$;

-- Estado inicial: anúncio A1 com 4 dias nos packs A e B, nome velho; A2 só no pack A.
SELECT pg_temp.expect('setup', pg_temp.up(jsonb_build_array(
  pg_temp.l(:'PA', 'A1', '2001-01-01', 'EI32', 'ADN1'), pg_temp.l(:'PA', 'A1', '2001-01-02', 'EI32', 'ADN1'),
  pg_temp.l(:'PA', 'A1', '2001-01-03', 'EI32', 'ADN1'), pg_temp.l(:'PA', 'A1', '2001-01-04', 'EI32', 'ADN1'),
  pg_temp.l(:'PB', 'A1', '2001-01-01', 'EI32', 'ADN1'), pg_temp.l(:'PB', 'A1', '2001-01-04', 'EI32', 'ADN1'),
  pg_temp.l(:'PA', 'A2', '2001-01-01', 'EI32', 'OUTRO'))), '7/0/0');

-- R1: refresh do pack A reenvia só os 2 últimos dias, já com o nome novo.
--     2 regravadas pelo passo 2 (carimbo do lote, 2031) + 2 renomeadas pelo passo 0 (dias fora do lote).
SELECT pg_temp.expect('R1.retorno', pg_temp.up(jsonb_build_array(
  pg_temp.l(:'PA', 'A1', '2001-01-03', 'EI34', 'ADO1', '2031-01-01'),
  pg_temp.l(:'PA', 'A1', '2001-01-04', 'EI34', 'ADO1', '2031-01-01'))), '0/2/2');
SELECT pg_temp.expect('R1.pack-inteiro', pg_temp.dias(:'PA', 'A1'),
  '01:EI34|ADO1|2031 02:EI34|ADO1|2031 03:EI34|ADO1|2031 04:EI34|ADO1|2031');

-- R2: o mesmo anúncio em OUTRO pack (fechado, sem refresh) guarda o nome da época dele;
--     outro anúncio do mesmo pack não é tocado.
SELECT pg_temp.expect('R2.outro-pack', pg_temp.dias(:'PB', 'A1'), '01:EI32|ADN1|2030 04:EI32|ADN1|2030');
SELECT pg_temp.expect('R2.outro-anuncio', pg_temp.dias(:'PA', 'A2'), '01:EI32|OUTRO|2030');

-- R3: mesmo payload de novo → nada escrito, carimbo parado (custo zero sem renomeação).
SELECT pg_temp.expect('R3.sem-renomear', pg_temp.up(jsonb_build_array(
  pg_temp.l(:'PA', 'A1', '2001-01-04', 'EI34', 'ADO1', '2032-01-01'))), '0/0/0');
SELECT pg_temp.expect('R3.carimbo-parado', pg_temp.dias(:'PA', 'A1'),
  '01:EI34|ADO1|2031 02:EI34|ADO1|2031 03:EI34|ADO1|2031 04:EI34|ADO1|2031');

-- R4: nome vazio recebido não propaga (não apaga o nome dos dias antigos).
SELECT pg_temp.expect('R4.vazio', split_part(pg_temp.up(jsonb_build_array(
  pg_temp.l(:'PA', 'A1', '2001-01-04', 'EI34', '', '2033-01-01'))), '/', 3), '0');
SELECT pg_temp.expect('R4.dias-antigos', pg_temp.dias(:'PA', 'A1'),
  '01:EI34|ADO1|2031 02:EI34|ADO1|2031 03:EI34|ADO1|2031 04:EI34||2033');
-- (o dia do lote vira '' pelo passo 2, como na 212; o backend não manda vazio: cai no nome de `ads`)
SELECT pg_temp.up(jsonb_build_array(pg_temp.l(:'PA', 'A1', '2001-01-04', 'EI34', 'ADO1', '2031-01-01')));

-- R5: anúncio novo (nada gravado) → só insere.
SELECT pg_temp.expect('R5.novo', pg_temp.up(jsonb_build_array(pg_temp.l(:'PA', 'A3', '2001-01-02', 'X', 'Y'))), '1/0/0');

-- R6: lote com um dia ANTIGO (refresh de período inteiro) e o mais recente gravado fora dele:
--     a comparação é com o mais recente gravado, e o nome vai para todos os dias.
SELECT pg_temp.expect('R6.dia-antigo', pg_temp.up(jsonb_build_array(
  pg_temp.l(:'PA', 'A1', '2001-01-01', 'EI35', 'ADP1', '2034-01-01'))), '0/1/3');
SELECT pg_temp.expect('R6.pack-inteiro', pg_temp.dias(:'PA', 'A1'),
  '01:EI35|ADP1|2034 02:EI35|ADP1|2034 03:EI35|ADP1|2034 04:EI35|ADP1|2034');

-- R7: payload sem coluna de nome → passo 0 não roda, sem erro.
SELECT pg_temp.expect('R7.sem-nome', pg_temp.up(jsonb_build_array(
  pg_temp.l(:'PA', 'A1', '2001-01-04', 'z', 'z') - ARRAY['campaign_name', 'adset_name', 'ad_name'] || '{"spend": 99}'::jsonb)), '0/1/0');

-- R8: rollup (ad_performance_daily) acompanha o ad_name propagado.
SELECT pg_temp.expect('R8.rollup', (select count(*) filter (where r.ad_name is distinct from am.ad_name)::text || '|' || count(*)
  from public.ad_metrics am join public.ad_performance_daily r using (user_id, pack_id, ad_id, date)
  where am.user_id = :'U'), '0|8');

-- R9: só uma coluna de nome no payload (as outras fora) → propaga só ela.
SELECT pg_temp.expect('R9.uma-coluna', pg_temp.up(jsonb_build_array(
  pg_temp.l(:'PA', 'A1', '2001-01-04', 'ignorada', 'ADQ1', '2035-01-01') - ARRAY['campaign_name', 'adset_name'])), '0/1/3');
SELECT pg_temp.expect('R9.dias', pg_temp.dias(:'PA', 'A1'),
  '01:EI35|ADQ1|2035 02:EI35|ADQ1|2035 03:EI35|ADQ1|2035 04:EI35|ADQ1|2035');

-- R11: renomear DE VOLTA para um nome já usado. Pack C com histórico partido (dia 01 "X",
--      dia 04 "Y"); o refresh manda o dia 05 como "X". O gravado mais recente é "Y" → é
--      renomeação, e o dia 04 vira "X". (Comparar com o dia mais antigo não veria nada.)
\set PC '00000000-0000-0000-0000-0000000022c0'
SELECT pg_temp.up(jsonb_build_array(pg_temp.l(:'PC', 'A9', '2001-01-01', 'C', 'X'), pg_temp.l(:'PC', 'A9', '2001-01-04', 'C', 'Y')));
SELECT pg_temp.expect('R11.volta', pg_temp.up(jsonb_build_array(pg_temp.l(:'PC', 'A9', '2001-01-05', 'C', 'X', '2036-01-01'))), '1/0/1');
SELECT pg_temp.expect('R11.dias', pg_temp.dias(:'PC', 'A9'), '01:C|X|2030 04:C|X|2036 05:C|X|2036');

-- R10: grants iguais à 212.
SELECT pg_temp.expect('R10.grants',
  has_function_privilege('authenticated', 'public.upsert_ad_metrics_changed(jsonb)', 'execute') || '|' ||
  has_function_privilege('service_role', 'public.upsert_ad_metrics_changed(jsonb)', 'execute') || '|' ||
  has_function_privilege('anon', 'public.upsert_ad_metrics_changed(jsonb)', 'execute'),
  'true|true|false');

\echo '220 OK'
ROLLBACK;
