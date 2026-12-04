-- ===========================================================================
-- Teste da migration 195 — o corte de MQL tem UMA regra
-- ===========================================================================
--
-- Regra: os cortes dos packs; um só valor -> ele; valores diferentes (NULL conta como
-- valor) -> sem corte. Cenário com 4 packs: A=40, B=60, C=sem corte, D=40.0 (o mesmo
-- número de A). Cada linha de dado tem 3 leads com notas 30, 50 e 70 (>=40: 2; >=60: 1).
-- Janela da série: 05 a 07/09; período: 01 a 07/09; tudo no dia 06, salvo dito.
--   SoA (A) · SoB (B) · Comp (A e B) · AeD (A e D) · AeC (A e C)
--   Janela (A no dia 06; B só no dia 02 — fora da janela, dentro do período)
--
-- R. resolve_pack_mql_leadscore_min dá o de sempre pela regra nova.
-- S. Série (seleção A,B,C,D): grupo puro conta pelo seu corte; grupo misto NA JANELA ->
--    nulo. O Janela, misto só no período, conta pelo corte da janela (decisão da 195: os
--    dias da série vêm de packs que concordam; a tela esconde o sparkline da linha "—").
-- C. Chat, lido COMO chat_readonly: sum(mql) por anúncio segue a mesma regra; total da
--    conversa (packs discordam) -> nulo; por pack -> número; valor forjado com pack fora
--    do escopo -> nulo; a fórmula de CPMQL do dicionário roda.
--
-- COMO RODAR (só no laboratório, com a 195 aplicada)
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/195_corte_mql_regra_unica.test.sql
-- ===========================================================================

BEGIN;

CREATE FUNCTION pg_temp.expect(rotulo text, obtido text, esperado text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF obtido IS DISTINCT FROM esperado THEN
    RAISE EXCEPTION 'FALHOU %: obtido=% esperado=%', rotulo, left(obtido, 400), left(esperado, 400);
  END IF;
END $$;

\set u  '''00000000-0000-4000-8000-000000000195'''
\set pa '''11111111-1111-4111-8111-00000000195a'''
\set pb '''11111111-1111-4111-8111-00000000195b'''
\set pc '''11111111-1111-4111-8111-00000000195c'''
\set pd '''11111111-1111-4111-8111-00000000195d'''

INSERT INTO auth.users (id) VALUES (:u::uuid) ON CONFLICT DO NOTHING;
INSERT INTO public.packs (id, user_id, name, level, adaccount_id, date_start, date_stop, ad_ids, mql_leadscore_min) VALUES
  (:pa::uuid, :u::uuid, 'Pack A', 'ad', 'act_195', '2026-09-01', '2026-09-07', ARRAY[]::text[], 40),
  (:pb::uuid, :u::uuid, 'Pack B', 'ad', 'act_195', '2026-09-01', '2026-09-07', ARRAY[]::text[], 60),
  (:pc::uuid, :u::uuid, 'Pack C', 'ad', 'act_195', '2026-09-01', '2026-09-07', ARRAY[]::text[], NULL),
  (:pd::uuid, :u::uuid, 'Pack D', 'ad', 'act_195', '2026-09-01', '2026-09-07', ARRAY[]::text[], 40.0);

INSERT INTO public.ads (ad_id, user_id, ad_name, account_id, adset_id, adset_name, campaign_id, campaign_name,
                        effective_status, media_type)
SELECT 't195-' || n, :u::uuid, n, 'act_195', 's195', 'Conj 195', 'c195', 'Camp 195', 'ACTIVE', 'video'
FROM unnest(ARRAY['SoA', 'SoB', 'Comp', 'AeD', 'AeC', 'Janela']) n;

INSERT INTO public.ad_metrics (id, user_id, pack_id, ad_id, date, ad_name, account_id, campaign_id, campaign_name,
    adset_id, adset_name, spend, impressions, clicks, inline_link_clicks, lpv, reach, frequency, leadscore_values)
SELECT x.dia || '-t195-' || x.nome || '-' || x.pack, :u::uuid, x.pack::uuid, 't195-' || x.nome, x.dia::date, x.nome,
       'act_195', 'c195', 'Camp 195', 's195', 'Conj 195', 10, 1000, 10, 8, 5, 1000, 1.0, ARRAY[30, 50, 70]::numeric[]
FROM (VALUES
  ('SoA',    :pa, '2026-09-06'),
  ('SoB',    :pb, '2026-09-06'),
  ('Comp',   :pa, '2026-09-06'), ('Comp', :pb, '2026-09-06'),
  ('AeD',    :pa, '2026-09-06'), ('AeD',  :pd, '2026-09-06'),
  ('AeC',    :pa, '2026-09-06'), ('AeC',  :pc, '2026-09-06'),
  ('Janela', :pa, '2026-09-06'), ('Janela', :pb, '2026-09-02')
) AS x(nome, pack, dia);

-- o rollup (128) tem de ter levado o histograma
SELECT pg_temp.expect('pre.rollup', (SELECT count(*) FROM public.ad_performance_daily
  WHERE user_id = :u::uuid AND cardinality(lead_scores) = 3)::text, '10');

-- ---------------------------------------------------------------------------
-- R. A seleção
-- ---------------------------------------------------------------------------
SELECT pg_temp.expect('R.so-A',   (public.resolve_pack_mql_leadscore_min(:u::uuid, ARRAY[:pa::uuid]) = 40)::text, 'true');
-- 40 e 40.0 são o mesmo corte (compara número; o texto depende de qual sobra no distinct)
SELECT pg_temp.expect('R.A-D',    (public.resolve_pack_mql_leadscore_min(:u::uuid, ARRAY[:pa::uuid, :pd::uuid]) = 40)::text, 'true');
SELECT pg_temp.expect('R.A-B',    public.resolve_pack_mql_leadscore_min(:u::uuid, ARRAY[:pa::uuid, :pb::uuid])::text, NULL);
SELECT pg_temp.expect('R.so-C',   public.resolve_pack_mql_leadscore_min(:u::uuid, ARRAY[:pc::uuid])::text, NULL);
SELECT pg_temp.expect('R.A-C',    public.resolve_pack_mql_leadscore_min(:u::uuid, ARRAY[:pa::uuid, :pc::uuid])::text, NULL);
SELECT pg_temp.expect('R.vazio',  public.resolve_pack_mql_leadscore_min(:u::uuid, ARRAY[]::uuid[])::text, NULL);
-- pack de outro dono: não é acessível, não entra (A é do ator; o forjado some)
SELECT pg_temp.expect('R.alheio-nao-conta', public.resolve_pack_mql_leadscore_min(
  '00000000-0000-4000-8000-0000000001ff'::uuid, ARRAY[:pa::uuid])::text, NULL);

-- ---------------------------------------------------------------------------
-- S. Série
-- ---------------------------------------------------------------------------
CREATE FUNCTION pg_temp.serie(p_packs uuid[]) RETURNS jsonb
LANGUAGE plpgsql AS $$
DECLARE r jsonb;
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', '00000000-0000-4000-8000-000000000195', 'role', 'authenticated')::text, true);
  SELECT public.fetch_manager_rankings_series_v2('00000000-0000-4000-8000-000000000195'::uuid,
    '2026-09-01'::date, '2026-09-07'::date, 'ad_name', p_packs, null, null, null, null, null,
    ARRAY['SoA', 'SoB', 'Comp', 'AeD', 'AeC', 'Janela'], 3) INTO r;
  RETURN r -> 'series_by_group';
END $$;

-- MQLs do dia 06 (posição pelo eixo, como o navegador lê)
CREATE FUNCTION pg_temp.mql06(p_serie jsonb, p_grupo text, p_metrica text DEFAULT 'mqls') RETURNS text
LANGUAGE sql AS $$
  SELECT coalesce(nullif(p_serie -> p_grupo -> p_metrica ->> ((o - 1)::int), ''), '<nulo>')
  FROM jsonb_array_elements_text(p_serie -> p_grupo -> 'axis') WITH ORDINALITY e(d, o)
  WHERE d = '2026-09-06'
$$;

CREATE TEMP TABLE s ON COMMIT DROP AS
SELECT pg_temp.serie(ARRAY[:pa::uuid, :pb::uuid, :pc::uuid, :pd::uuid]) AS todos,
       pg_temp.serie(ARRAY[:pa::uuid, :pd::uuid]) AS concordam;

SELECT pg_temp.expect('S.SoA',    pg_temp.mql06((SELECT todos FROM s), 'SoA'), '2');
SELECT pg_temp.expect('S.SoB',    pg_temp.mql06((SELECT todos FROM s), 'SoB'), '1');
SELECT pg_temp.expect('S.Comp',   pg_temp.mql06((SELECT todos FROM s), 'Comp'), '<nulo>');
SELECT pg_temp.expect('S.AeD',    pg_temp.mql06((SELECT todos FROM s), 'AeD'), '4');
SELECT pg_temp.expect('S.AeC',    pg_temp.mql06((SELECT todos FROM s), 'AeC'), '<nulo>');
SELECT pg_temp.expect('S.Janela-puro-na-janela', pg_temp.mql06((SELECT todos FROM s), 'Janela'), '2');
SELECT pg_temp.expect('S.Comp-taxa', pg_temp.mql06((SELECT todos FROM s), 'Comp', 'mql_rate'), '<nulo>');
SELECT pg_temp.expect('S.Comp-cpmql', pg_temp.mql06((SELECT todos FROM s), 'Comp', 'cpmql'), '<nulo>');
SELECT pg_temp.expect('S.Comp-gasto-continua', pg_temp.mql06((SELECT todos FROM s), 'Comp', 'spend'), '20');
SELECT pg_temp.expect('S.concordam-Janela', pg_temp.mql06((SELECT concordam FROM s), 'Janela'), '2');
SELECT pg_temp.expect('S.concordam-AeD',    pg_temp.mql06((SELECT concordam FROM s), 'AeD'), '4');

-- ---------------------------------------------------------------------------
-- C. Chat, como chat_readonly
-- ---------------------------------------------------------------------------
SELECT public.chat_open_scope(:u::uuid, ARRAY[:pa::uuid, :pb::uuid, :pc::uuid, :pd::uuid], NULL, 300) ->> 'token' AS token \gset
SELECT set_config('app.chat_scope_token', :'token', true) IS NOT NULL AS ok;
SET LOCAL ROLE chat_readonly;
SET LOCAL search_path TO chat;

SELECT jsonb_object_agg(anuncio, coalesce(m::text, '<nulo>')) AS por_nome
FROM (SELECT anuncio, sum(mql) AS m FROM ad_daily GROUP BY anuncio) t \gset
SELECT coalesce(sum(mql)::text, '<nulo>') AS total FROM ad_daily \gset
SELECT jsonb_object_agg(pack, m) AS por_pack FROM (SELECT pack, sum(mql) AS m FROM ad_daily GROUP BY pack) t \gset
SELECT coalesce(sum(row('11111111-1111-4111-8111-0000000001ff'::uuid, 5)::chat.mql)::text, '<nulo>') AS forjado \gset
SELECT round(sum(spend) / nullif(sum(mql), 0), 2)::text AS cpmql_soa FROM ad_daily WHERE anuncio = 'SoA' \gset
SELECT round(sum(mql)::numeric / nullif(sum(leads), 0), 4)::text AS taxa_soa FROM ad_daily WHERE anuncio = 'SoA' \gset
SELECT coalesce(sum(mql)::text, '<nulo>') AS vazio FROM ad_daily WHERE false \gset

RESET ROLE;

SELECT pg_temp.expect('C.por-nome', :'por_nome',
  '{"AeC": "<nulo>", "AeD": "4", "SoA": "2", "SoB": "1", "Comp": "<nulo>", "Janela": "<nulo>"}');
SELECT pg_temp.expect('C.total-discorda', :'total', '<nulo>');
SELECT pg_temp.expect('C.por-pack', :'por_pack', '{"Pack A": 10, "Pack B": 3, "Pack C": null, "Pack D": 2}');
SELECT pg_temp.expect('C.forjado', :'forjado', '<nulo>');
SELECT pg_temp.expect('C.cpmql', :'cpmql_soa', '5.00');
SELECT pg_temp.expect('C.taxa', :'taxa_soa', '0.6667');
SELECT pg_temp.expect('C.sem-linhas', :'vazio', '<nulo>');

DO $$ BEGIN RAISE NOTICE 'OK: 195 — regra unica do corte de MQL, 26 checagens'; END $$;

ROLLBACK;
