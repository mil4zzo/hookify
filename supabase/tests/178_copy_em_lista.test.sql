-- ===========================================================================
-- Teste da migration 178 (aplicada como 174) — copy e headline do chat viram LISTAS
-- ===========================================================================
--
-- V1. Criativo SIMPLES: lista de um item, sem espaco nas pontas.
-- V2. Criativo DINAMICO: todas as variacoes, na ordem da Meta; texto em branco nao entra.
-- V3. Dinamico ainda sem texto recoletado (spec so com videos): NULL, nao lista vazia.
-- V4. Tem os dois: a lista vence (o `body` e so uma das variacoes).
-- V5. Dado malformado (`bodies` objeto em vez de lista): NULL, sem erro.
-- F1. A ferramenta get_creatives por NOME junta os textos DISTINTOS das variacoes e
--     conta as variacoes sem texto.
-- F2. Por ad_id: uma linha por variacao, com as listas.
--
-- Tudo lido COMO o papel do chat (chat_readonly) e com escopo real (chat_open_scope):
-- e o caminho que o modelo usa, nao uma consulta de superusuario.
--
-- F1/F2 rodam o texto REAL das consultas da ferramenta, embrulhado pelo sandbox
-- (nao uma copia que pode divergir). Gere antes, a partir de backend/:
--   py -c "import sys; sys.path.insert(0,'.'); from app.services.chat import tools, sandbox as s; open('../ferramenta.sql','w',encoding='utf-8').write('PREPARE por_nome(text[]) AS\n'+s.build_wrapper(tools._CREATIVES_BY_NAME)+';\nPREPARE por_id(text[]) AS\n'+s.build_wrapper(tools._CREATIVES_BY_ID)+';\n')"
--
-- COMO RODAR (so no laboratorio, com a 178 aplicada)
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -v ferramenta=ferramenta.sql -f supabase/tests/178_copy_em_lista.test.sql
-- ===========================================================================

BEGIN;

CREATE FUNCTION pg_temp.expect(rotulo text, obtido jsonb, esperado jsonb) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF obtido IS DISTINCT FROM esperado THEN
    RAISE EXCEPTION 'FALHOU %: obtido=% esperado=%', rotulo, obtido, esperado;
  END IF;
END $$;

\set u '''00000000-0000-4000-8000-000000000174'''
\set p '''11111111-1111-4111-8111-000000001741'''

INSERT INTO auth.users (id) VALUES (:u::uuid) ON CONFLICT DO NOTHING;
INSERT INTO public.packs (id, user_id, name, level, adaccount_id, date_start, date_stop, ad_ids) VALUES
  (:p::uuid, :u::uuid, 'lab 174 copy', 'ad', 'act_174', '2026-09-01', '2026-09-02', ARRAY[]::text[]);

INSERT INTO public.ads (ad_id, user_id, ad_name, account_id, adset_id, adset_name, campaign_id, campaign_name,
                        effective_status, media_type, pack_ids, creative)
SELECT x.ad_id, :u::uuid, x.nome, 'act_174', 's174', 'Conj 174', 'c174', 'Camp 174', 'ACTIVE', 'video',
       ARRAY[:p::uuid], x.cr::jsonb
FROM (VALUES
  ('t174-s',  'Simples',  '{"body": "  Copy unica ", "title": "Titulo unico"}'),
  ('t174-d1', 'Dinamico', '{"body": "", "asset_feed_spec": {"videos": [{"video_id": "v1"}],
                             "bodies": [{"text": "C1"}, {"text": "   "}, {"text": " C2 "}],
                             "titles": [{"text": "T1"}, {"text": "T2"}]}}'),
  ('t174-d2', 'Dinamico', '{"title": "", "asset_feed_spec": {"bodies": [{"text": "C2"}, {"text": "C3"}]}}'),
  ('t174-d3', 'Dinamico', '{"asset_feed_spec": {"videos": [{"video_id": "v3"}]}}'),
  ('t174-a',  'Ambos',    '{"body": "Velha", "asset_feed_spec": {"bodies": [{"text": "N1"}, {"text": "N2"}]}}'),
  ('t174-x',  'Estranho', '{"asset_feed_spec": {"bodies": {"text": "nao e lista"}}}')
) AS x(ad_id, nome, cr);

-- Escopo real, como o backend abre para uma mensagem.
SELECT public.chat_open_scope(:u::uuid, ARRAY[:p::uuid], NULL, 300) ->> 'token' AS token \gset
SELECT set_config('app.chat_scope_token', :'token', true) IS NOT NULL AS ok;

-- A partir daqui, o papel do chat. O search_path e o que o LOGIN do papel recebe
-- (ALTER ROLE ... SET search_path = chat, na 150) — SET ROLE nao aplica sozinho.
SET LOCAL ROLE chat_readonly;
SET LOCAL search_path TO chat;

SELECT jsonb_object_agg(ad_id, jsonb_build_object('c', copies, 'h', headlines)) AS v
  FROM chat.ads \gset

\i :ferramenta
EXECUTE por_nome(ARRAY['Dinamico', 'Simples', 'Fora do pack']) \gset nome_
EXECUTE por_id(ARRAY['t174-d2']) \gset id_

RESET ROLE;

-- V1..V5
SELECT pg_temp.expect('V1.simples',       :'v'::jsonb -> 't174-s',  '{"c": ["Copy unica"], "h": ["Titulo unico"]}');
SELECT pg_temp.expect('V2.dinamico',      :'v'::jsonb -> 't174-d1', '{"c": ["C1", "C2"], "h": ["T1", "T2"]}');
SELECT pg_temp.expect('V2b.sem-headline', :'v'::jsonb -> 't174-d2', '{"c": ["C2", "C3"], "h": null}');
SELECT pg_temp.expect('V3.nao-recoletado',:'v'::jsonb -> 't174-d3', '{"c": null, "h": null}');
SELECT pg_temp.expect('V4.lista-vence',   :'v'::jsonb -> 't174-a',  '{"c": ["N1", "N2"], "h": null}');
SELECT pg_temp.expect('V5.malformado',    :'v'::jsonb -> 't174-x',  '{"c": null, "h": null}');

-- F1. Por nome: textos distintos das 3 variacoes; 1 variacao sem texto; "Fora do pack" nao volta.
SELECT pg_temp.expect('F1.nomes', (SELECT jsonb_agg(r ->> 'anuncio') FROM jsonb_array_elements(:'nome_coalesce'::jsonb) r),
                      '["Dinamico", "Simples"]');
SELECT pg_temp.expect('F1.dinamico',
  (SELECT jsonb_build_object('var', r -> 'variacoes', 'c', r -> 'copies', 'cd', r -> 'copies_distintas',
                             'h', r -> 'headlines', 'hd', r -> 'headlines_distintas', 'sem', r -> 'variacoes_sem_copy')
     FROM jsonb_array_elements(:'nome_coalesce'::jsonb) r WHERE r ->> 'anuncio' = 'Dinamico'),
  '{"var": 3, "c": ["C1", "C2", "C3"], "cd": 3, "h": ["T1", "T2"], "hd": 2, "sem": 1}');
SELECT pg_temp.expect('F1.simples',
  (SELECT jsonb_build_object('c', r -> 'copies', 'cd', r -> 'copies_distintas', 'sem', r -> 'variacoes_sem_copy')
     FROM jsonb_array_elements(:'nome_coalesce'::jsonb) r WHERE r ->> 'anuncio' = 'Simples'),
  '{"c": ["Copy unica"], "cd": 1, "sem": 0}');

-- F2. Por ad_id.
SELECT pg_temp.expect('F2.por-id',
  (SELECT jsonb_build_object('c', r -> 'copies', 'h', r -> 'headlines') FROM jsonb_array_elements(:'id_coalesce'::jsonb) r),
  '{"c": ["C2", "C3"], "h": null}');

DO $$ BEGIN RAISE NOTICE 'OK: 174 — copy em lista, 10 checagens'; END $$;

ROLLBACK;
