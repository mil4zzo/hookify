-- Teste da migration 215: resumo do pack e lista de anúncios do pack direto de ad_metrics.
--
-- COMO RODAR (lab com a 215 aplicada COMO postgres, nunca prod):
--   PGOPTIONS='-c role=postgres' psql -d hookify_lab -X -v ON_ERROR_STOP=1 -1 -f supabase/migrations/215_resumo_do_pack_numa_ida.sql
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -f supabase/tests/215_resumo_do_pack_numa_ida.test.sql
-- Tudo numa transação que termina em ROLLBACK. Sai com "215 OK" ou na primeira falha.
--
-- Diferencial: para TODO pack do lab, o caminho antigo do Python (mapa → id composto
-- `{dia}-{ad_id}` → ad_metrics do pack, mais inventário) contra as funções novas.
-- Casos sintéticos: pack só de inventário, união sem contar duas vezes, inventário de outro
-- pack fora, pack de outro silo → NULL, chave vazia não conta; e quem pode executar.
--
-- SABOTAGENS (cada uma tem de falhar no caso indicado):
--   1. Tirar o filtro `m.pack_id = p_pack_id` de pack_stats_essential         → diferencial
--   2. Tirar o `union all` do inventário de pack_stats_essential               → diferencial
--   3. `count(` no lugar de `count(distinct` em uniqueAds                      → diferencial
--   4. Tirar o `exists` do pack (devolve objeto para pack alheio)              → S04
--   5. Tirar o inventário de pack_ad_ids                                       → diferencial
-- (rodadas em 08/12: as 5 falharam onde indicado.)

\set ON_ERROR_STOP on
\set QUIET on
\pset tuples_only on
\pset format unaligned
BEGIN;

CREATE FUNCTION pg_temp.expect(p_label text, p_got text, p_want text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF p_got IS DISTINCT FROM p_want THEN
    RAISE EXCEPTION E'FALHOU %\n   esperado: %\n   obtido:   %', p_label, left(p_want, 300), left(p_got, 300);
  END IF;
END $$;

-- ------------------------------------------------------------------ diferencial (todo pack)
DO $$
DECLARE
  r record; v_velho jsonb; v_novo jsonb; v_ids_velho text[]; v_ids_novo text[]; n int := 0;
BEGIN
  FOR r IN SELECT id, user_id FROM public.packs LOOP
    WITH m AS (
      SELECT a.ad_id, a.ad_name, a.campaign_id, a.adset_id, a.spend
      FROM public.ad_metric_pack_map mp
      JOIN public.ad_metrics a ON a.user_id = mp.user_id AND a.pack_id = mp.pack_id
        AND a.id = to_char(mp.metric_date, 'YYYY-MM-DD') || '-' || mp.ad_id
      WHERE mp.user_id = r.user_id AND mp.pack_id = r.id),
    l AS (SELECT * FROM m UNION ALL
          SELECT ad_id, ad_name, campaign_id, adset_id, NULL FROM public.ad_pack_inventory
          WHERE user_id = r.user_id AND pack_id = r.id)
    SELECT jsonb_build_object(
      'totalSpend', round(coalesce((SELECT sum(spend) FROM m), 0), 2),
      'uniqueAds', (SELECT count(DISTINCT ad_id) FROM l WHERE ad_id <> ''),
      'uniqueAdNames', (SELECT count(DISTINCT ad_name) FROM l WHERE ad_name <> ''),
      'uniqueCampaigns', (SELECT count(DISTINCT campaign_id) FROM l WHERE campaign_id <> ''),
      'uniqueAdsets', (SELECT count(DISTINCT adset_id) FROM l WHERE adset_id <> '')),
      (SELECT array_agg(DISTINCT ad_id ORDER BY ad_id) FROM (
         SELECT ad_id FROM public.ad_metric_pack_map WHERE user_id = r.user_id AND pack_id = r.id
         UNION SELECT ad_id FROM public.ad_pack_inventory WHERE user_id = r.user_id AND pack_id = r.id) x
       WHERE ad_id <> '')
    INTO v_velho, v_ids_velho;
    v_novo := public.pack_stats_essential(r.user_id, r.id);
    v_ids_novo := public.pack_ad_ids(r.user_id, r.id);
    PERFORM pg_temp.expect('diferencial stats pack ' || r.id, v_novo::text, v_velho::text);
    PERFORM pg_temp.expect('diferencial ad_ids pack ' || r.id, v_ids_novo::text, coalesce(v_ids_velho, '{}')::text);
    n := n + 1;
  END LOOP;
  IF n < 10 THEN RAISE EXCEPTION 'diferencial com só % packs — lab vazio?', n; END IF;
  RAISE NOTICE '215: % packs comparados', n;
END $$;

-- ------------------------------------------------------------------ casos sintéticos
-- Silo novo, sem métricas: o inventário dita os casos; uma linha de métrica de um pack real
-- é copiada para o pack sintético (mesmas colunas, pack trocado) para o caso de união.
\set u1 '''aaaaaaaa-0000-4000-8000-000000000215'''
\set u2 '''bbbbbbbb-0000-4000-8000-000000000215'''
\set p1 '''aaaaaaaa-1111-4000-8000-000000000215'''
\set p2 '''aaaaaaaa-2222-4000-8000-000000000215'''

INSERT INTO public.packs (id, user_id, name, date_start, date_stop, level) VALUES
  (:p1, :u1, 't215 p1', '2026-01-01', '2026-01-31', 'ad'),
  (:p2, :u1, 't215 p2', '2026-01-01', '2026-01-31', 'ad');

-- S01: pack só de inventário conta anúncios/nomes/pais, gasto 0.
INSERT INTO public.ad_pack_inventory (user_id, pack_id, ad_id, ad_name, campaign_id, adset_id, first_active_date, last_active_date) VALUES
  (:u1, :p1, 'a', 'AD a', 'c1', 's1', '2026-01-01', '2026-01-31'),
  (:u1, :p1, 'b', 'AD b', 'c2', 's2', '2026-01-01', '2026-01-31'),
  (:u1, :p1, 'v', '',     '',   NULL, '2026-01-01', '2026-01-31'),  -- chaves vazias não contam
  (:u1, :p2, 'x', 'AD x', 'c9', 's9', '2026-01-01', '2026-01-31');  -- outro pack: fora
SELECT pg_temp.expect('S01 só inventário',
  public.pack_stats_essential(:u1, :p1)::text,
  '{"totalSpend": 0.00, "uniqueAds": 3, "uniqueAdsets": 2, "uniqueAdNames": 2, "uniqueCampaigns": 2}'::jsonb::text);

-- S02: "a" com dois dias de métrica e também no inventário: gasto soma, anúncio conta uma vez.
INSERT INTO public.ad_metrics
SELECT (jsonb_populate_record(NULL::public.ad_metrics, to_jsonb(m) || jsonb_build_object(
          'user_id', :u1, 'pack_id', :p1, 'ad_id', 'a', 'ad_name', 'AD a', 'campaign_id', 'c1',
          'adset_id', 's1', 'spend', d.spend, 'date', d.dia, 'id', d.dia || '-a'))).*
FROM (SELECT * FROM public.ad_metrics LIMIT 1) m,
     (VALUES ('2026-01-01', 10.004), ('2026-01-02', 5)) d(dia, spend);
SELECT pg_temp.expect('S02 união sem contar duas vezes',
  public.pack_stats_essential(:u1, :p1)::text,
  '{"totalSpend": 15.00, "uniqueAds": 3, "uniqueAdsets": 2, "uniqueAdNames": 2, "uniqueCampaigns": 2}'::jsonb::text);

-- S03: o pack vizinho do mesmo silo só vê o que é dele.
SELECT pg_temp.expect('S03 pack vizinho',
  public.pack_stats_essential(:u1, :p2)::text,
  '{"totalSpend": 0.00, "uniqueAds": 1, "uniqueAdsets": 1, "uniqueAdNames": 1, "uniqueCampaigns": 1}'::jsonb::text);

-- S04: pack de outro silo → NULL (o Python devolve {}).
SELECT pg_temp.expect('S04 outro silo', public.pack_stats_essential(:u2, :p1)::text, NULL);

-- S05/S06: lista de anúncios — métricas ∪ inventário, distinta, sem vazio; outro pack fora.
SELECT pg_temp.expect('S05 ad_ids p2', public.pack_ad_ids(:u1, :p2)::text, '{x}');
SELECT pg_temp.expect('S06 ad_ids p1', public.pack_ad_ids(:u1, :p1)::text, '{a,b,v}');

-- S07: quem executa.
SELECT pg_temp.expect('S07 anon não executa',
  has_function_privilege('anon', 'public.pack_stats_essential(uuid, uuid)', 'EXECUTE')::text
  || has_function_privilege('anon', 'public.pack_ad_ids(uuid, uuid)', 'EXECUTE')::text, 'falsefalse');
SELECT pg_temp.expect('S07 authenticated e service_role executam',
  (has_function_privilege('authenticated', 'public.pack_stats_essential(uuid, uuid)', 'EXECUTE')
   AND has_function_privilege('service_role', 'public.pack_stats_essential(uuid, uuid)', 'EXECUTE')
   AND has_function_privilege('authenticated', 'public.pack_ad_ids(uuid, uuid)', 'EXECUTE')
   AND has_function_privilege('service_role', 'public.pack_ad_ids(uuid, uuid)', 'EXECUTE'))::text, 'true');

-- S08: sob RLS, o dono vê o próprio pack; outro usuário com o mesmo p_user_id não vê nada.
SET LOCAL ROLE authenticated;
SELECT set_config('request.jwt.claims', '{"sub":"aaaaaaaa-0000-4000-8000-000000000215","role":"authenticated"}', true);
SELECT pg_temp.expect('S08 dono sob RLS', (public.pack_stats_essential(:u1, :p1)->>'uniqueAds'), '3');
SELECT set_config('request.jwt.claims', '{"sub":"bbbbbbbb-0000-4000-8000-000000000215","role":"authenticated"}', true);
SELECT pg_temp.expect('S08 intruso sob RLS', public.pack_stats_essential(:u1, :p1)::text, NULL);
SELECT pg_temp.expect('S08 intruso sem ad_ids', public.pack_ad_ids(:u1, :p1)::text, '{}');
RESET ROLE;

\echo 215 OK
ROLLBACK;
