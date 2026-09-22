-- ===========================================================================
-- Teste da migration 175 — chat.ads diz de qual pack e cada linha
-- ===========================================================================
--
-- Cenario: conversa com DOIS packs que compartilham um anuncio (em 22/09 nenhum anuncio
-- estava em dois packs existentes — o risco e latente, e este teste o fixa antes).
--   'Comp'  (t175-x) nos dois packs
--   'SoUm'  (t175-y) so no pack Um
--   'SoDois'(t175-z) so no pack Dois
--
-- P1. A linha do anuncio compartilhado aparece uma vez POR PACK, e cada uma diz o seu.
-- P2. Filtrar por `pack` funciona (a consulta que falhava com 42703 em 22/09).
-- P3. count(distinct ad_id) conta 3 anuncios; count(*) conta 4 — o grao documentado.
-- F1. get_creatives por NOME: o compartilhado e 1 variacao (nao 2) e lista os 2 packs.
-- F2. get_creatives por ad_id: uma linha por pack, cada uma com o seu.
--
-- Tudo lido COMO chat_readonly com escopo real (chat_open_scope), rodando o texto REAL
-- da ferramenta. Gere antes, a partir de backend/ (mesmo comando da 174):
--   py -c "import sys; sys.path.insert(0,'.'); from app.services.chat import tools, sandbox as s; open('../ferramenta.sql','w',encoding='utf-8').write('PREPARE por_nome(text[]) AS\n'+s.build_wrapper(tools._CREATIVES_BY_NAME)+';\nPREPARE por_id(text[]) AS\n'+s.build_wrapper(tools._CREATIVES_BY_ID)+';\n')"
--
-- COMO RODAR (so no laboratorio, com a 175 aplicada)
--   psql -d hookify_lab -X -v ON_ERROR_STOP=1 -v ferramenta=ferramenta.sql -f supabase/tests/175_ads_com_pack.test.sql
-- ===========================================================================

BEGIN;

CREATE FUNCTION pg_temp.expect(rotulo text, obtido jsonb, esperado jsonb) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF obtido IS DISTINCT FROM esperado THEN
    RAISE EXCEPTION 'FALHOU %: obtido=% esperado=%', rotulo, obtido, esperado;
  END IF;
END $$;

\set u  '''00000000-0000-4000-8000-000000000175'''
\set p1 '''11111111-1111-4111-8111-000000001751'''
\set p2 '''11111111-1111-4111-8111-000000001752'''

INSERT INTO auth.users (id) VALUES (:u::uuid) ON CONFLICT DO NOTHING;
INSERT INTO public.packs (id, user_id, name, level, adaccount_id, date_start, date_stop, ad_ids) VALUES
  (:p1::uuid, :u::uuid, 'Pack Um',   'ad', 'act_175', '2026-09-01', '2026-09-02', ARRAY[]::text[]),
  (:p2::uuid, :u::uuid, 'Pack Dois', 'ad', 'act_175', '2026-09-01', '2026-09-02', ARRAY[]::text[]);

INSERT INTO public.ads (ad_id, user_id, ad_name, account_id, adset_id, adset_name, campaign_id, campaign_name,
                        effective_status, media_type, pack_ids, creative)
SELECT x.ad_id, :u::uuid, x.nome, 'act_175', 's175', 'Conj 175', 'c175', 'Camp 175', 'ACTIVE', 'video',
       x.packs, '{"body": "Copy"}'::jsonb
FROM (VALUES
  ('t175-x', 'Comp',   ARRAY[:p1::uuid, :p2::uuid]),
  ('t175-y', 'SoUm',   ARRAY[:p1::uuid]),
  ('t175-z', 'SoDois', ARRAY[:p2::uuid])
) AS x(ad_id, nome, packs);

SELECT public.chat_open_scope(:u::uuid, ARRAY[:p1::uuid, :p2::uuid], NULL, 300) ->> 'token' AS token \gset
SELECT set_config('app.chat_scope_token', :'token', true) IS NOT NULL AS ok;

-- O search_path e o que o LOGIN do papel recebe (150); SET ROLE nao aplica sozinho.
SET LOCAL ROLE chat_readonly;
SET LOCAL search_path TO chat;

SELECT jsonb_agg(jsonb_build_array(ad_id, pack) ORDER BY ad_id, pack) AS linhas FROM chat.ads \gset
SELECT jsonb_agg(ad_id ORDER BY ad_id) AS filtro FROM chat.ads WHERE pack = 'Pack Um' \gset
SELECT jsonb_build_array(count(DISTINCT ad_id), count(*)) AS contagem FROM chat.ads \gset

\i :ferramenta
EXECUTE por_nome(ARRAY['Comp']) \gset nome_
EXECUTE por_id(ARRAY['t175-x']) \gset id_

RESET ROLE;

SELECT pg_temp.expect('P1.uma-linha-por-pack', :'linhas'::jsonb,
  '[["t175-x", "Pack Dois"], ["t175-x", "Pack Um"], ["t175-y", "Pack Um"], ["t175-z", "Pack Dois"]]');
SELECT pg_temp.expect('P2.filtro-por-pack', :'filtro'::jsonb, '["t175-x", "t175-y"]');
SELECT pg_temp.expect('P3.distinct-3-linhas-4', :'contagem'::jsonb, '[3, 4]');

SELECT pg_temp.expect('F1.compartilhado-conta-1',
  (SELECT jsonb_build_object('var', r -> 'variacoes', 'packs', r -> 'packs', 'sem', r -> 'variacoes_sem_copy')
     FROM jsonb_array_elements(:'nome_coalesce'::jsonb) r),
  '{"var": 1, "packs": "Pack Dois, Pack Um", "sem": 0}');
SELECT pg_temp.expect('F2.por-id-uma-por-pack',
  (SELECT jsonb_agg(r ->> 'pack' ORDER BY r ->> 'pack') FROM jsonb_array_elements(:'id_coalesce'::jsonb) r),
  '["Pack Dois", "Pack Um"]');

DO $$ BEGIN RAISE NOTICE 'OK: 175 — ads com pack, 5 checagens'; END $$;

ROLLBACK;
