-- Teste da 210: `cached_thumbs_by_ad_names` tem de achar, para os nomes pedidos, a mesma
-- miniatura que o backend achava com a busca por nome exato + a varredura de 20 mil
-- anúncios (`get_cached_thumbs_by_ad_names` até a 209) — nos casos de borda e em todo
-- silo do laboratório.
--
-- ORDEM DE PROPÓSITO (como na 209): bordas (B) antes do diferencial (A), cada borda com um
-- nome só dela, para cada sabotagem ser vista falhando na borda que lhe corresponde.
--
-- Sabotagens que TÊM de fazer este teste falhar (rodadas em 06/12, cada uma vista falhando):
--   1. tirar o `coalesce(..., '[]')` ............................. falha em B1
--   2. chave do pedido sem `lower` ............................... falha em B5
--   3. corte do anúncio só com espaço/tab/quebras/NBSP ........... falha em B10
--   4. tirar `a.user_id = p_user_id` ............................. falha em B2
--   5. tirar o filtro de miniatura vazia ......................... falha em B3
--   6. `order by a.ad_id desc` ................................... falha em B4
--   7. `thumb_source_url` fora do objeto ......................... falha em B6
--   8. `limit 1000` nas chaves ................................... falha em B7
--   9. REVOKE sem `authenticated` (como migrations mais antigas) .. falha em B8
--  10. tirar o `distinct` das chaves ............................. falha em B9
-- O diferencial (A) fica por último como rede: cobre os silos reais e os sintéticos daqui.
--
-- APLICAR A 210 NO LABORATÓRIO COMO `postgres` (PGOPTIONS='-c role=postgres'): o default do
-- `postgres` dá EXECUTE a authenticated, como em produção. Aplicada como hookify_lab (sem
-- default), a função nasce sem esse grant e B8 não provaria nada — B8.dono-postgres barra.
\set ON_ERROR_STOP on
\timing off
BEGIN;
-- O PostgREST do Supabase roda em UTC; o laboratório, em America/Sao_Paulo.
SET LOCAL timezone = 'UTC';

CREATE FUNCTION pg_temp.expect(rotulo text, obtido text, esperado text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF obtido IS DISTINCT FROM esperado THEN
    RAISE EXCEPTION 'FALHOU %: obtido=% esperado=%', rotulo, obtido, esperado;
  END IF;
END $$;

-- ad_id de cada nome pedido, como texto ordenado (o que as bordas comparam).
CREATE FUNCTION pg_temp.ids(u uuid, nomes text[]) RETURNS text
LANGUAGE sql AS $$
  SELECT coalesce(string_agg(e->>'ad_id', ',' ORDER BY e->>'ad_id'), '')
  FROM jsonb_array_elements(public.cached_thumbs_by_ad_names(u, nomes)) e
$$;

-- Corte e chave do diferencial (A): os 29 brancos do strip() do Python; lower no lugar de
-- casefold (a diferença aceita, no cabeçalho da 210).
CREATE FUNCTION pg_temp.corta(t text) RETURNS text LANGUAGE sql IMMUTABLE AS
  $$ SELECT btrim(t, E'\t\n\u000B\f\r\u001C\u001D\u001E\u001F \u0085\u00A0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200A\u2028\u2029\u202F\u205F\u3000') $$;
CREATE FUNCTION pg_temp.chave(t text) RETURNS text LANGUAGE sql IMMUTABLE AS
  $$ SELECT lower(btrim(t, E'\t\n\u000B\f\r\u001C\u001D\u001E\u001F \u0085\u00A0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200A\u2028\u2029\u202F\u205F\u3000')) $$;

\set u_a    '''00000000-0000-4000-8000-000000000210'''
\set u_b    '''00000000-0000-4000-8000-000000000211'''
\set u_mil  '''00000000-0000-4000-8000-000000000212'''

-- Cada borda tem o seu nome. 'AD Um': três anúncios sem miniatura (NULL, vazio, só espaço)
-- com ad_id menor que os dois com miniatura. ' ad dois ': gravado com espaço e minúscula.
-- 'AD Tres': só anúncio sem miniatura. 'AD Vizinho': o vizinho (u_b) tem ad_id menor.
-- 'AD Quatro'…'AD Sete': brancos que não são espaço nas pontas (o Python os corta no pedido).
INSERT INTO public.ads (ad_id, user_id, ad_name, thumb_storage_path, thumb_cached_at, thumb_source_url) VALUES
  ('t210-a1', :u_a::uuid, 'AD Um', NULL, NULL, NULL),
  ('t210-a2', :u_a::uuid, 'AD Um', '', NULL, NULL),
  ('t210-a3', :u_a::uuid, 'AD Um', '   ', NULL, NULL),
  ('t210-a4', :u_a::uuid, 'AD Um', 'p/um-4', '2026-11-09 23:00:00+00', 'https://src/4'),
  ('t210-a5', :u_a::uuid, 'AD Um', 'p/um-5', '2026-11-10 23:00:00+00', 'https://src/5'),
  ('t210-a6', :u_a::uuid, ' ad dois ', 'p/dois', NULL, NULL),
  ('t210-a7', :u_a::uuid, 'AD Tres', NULL, NULL, NULL),
  ('t210-a8', :u_a::uuid, 'AD Tres', '', NULL, NULL),
  ('t210-a9', :u_a::uuid, 'AD Vizinho', 'p/viz-a', NULL, NULL),
  ('t210-a0', :u_b::uuid, 'AD Vizinho', 'p/viz-b', NULL, NULL),
  ('t210-q1', :u_a::uuid, E'AD Quatro\t', 'p/quatro', NULL, NULL),
  ('t210-q2', :u_a::uuid, E'\u00A0AD Cinco\r\n', 'p/cinco', NULL, NULL),
  ('t210-q3', :u_a::uuid, E'AD Seis\u202F', 'p/seis', NULL, NULL),
  ('t210-q4', :u_a::uuid, E'\u3000AD Sete\u0085\u001F', 'p/sete', NULL, NULL);

INSERT INTO public.ads (ad_id, user_id, ad_name, thumb_storage_path)
SELECT 't210-m-' || i, :u_mil::uuid, 'N' || lpad(i::text, 5, '0'), 'p/m-' || i
FROM generate_series(1, 1200) i;

-- B1: nada achado = lista vazia, nunca NULL (o backend itera a resposta).
SELECT pg_temp.expect('B1.vazio-nao-e-null',
  (SELECT public.cached_thumbs_by_ad_names(:u_a::uuid, ARRAY['nao-existe']))::text, '[]');
SELECT pg_temp.expect('B1.lista-vazia',
  (SELECT public.cached_thumbs_by_ad_names(:u_a::uuid, ARRAY[]::text[]))::text, '[]');

-- B5: o pedido chega cortado e com caixa própria; o gravado tem espaço e outra caixa.
SELECT pg_temp.expect('B5.variante-de-caixa-e-espaco', pg_temp.ids(:u_a::uuid, ARRAY['AD DOIS']), 't210-a6');

-- B10: todo branco que o strip() corta (tab, quebras, NBSP, espaço estreito, ideográfico,
-- NEL, separador) também sai do gravado — senão o nome nunca acharia a miniatura e a
-- reenviaria ao Storage a cada refresh.
SELECT pg_temp.expect('B10.brancos-do-strip',
  pg_temp.ids(:u_a::uuid, ARRAY['AD Quatro', 'AD Cinco', 'AD Seis', 'AD Sete']), 't210-q1,t210-q2,t210-q3,t210-q4');

-- B2: o vizinho tem o mesmo nome com ad_id menor — não pode vazar.
SELECT pg_temp.expect('B2.vizinho-nao-vaza', pg_temp.ids(:u_a::uuid, ARRAY['AD Vizinho']), 't210-a9');

-- B3: nome cujos anúncios não têm miniatura (NULL ou vazia) não volta.
SELECT pg_temp.expect('B3.sem-miniatura-nao-volta', pg_temp.ids(:u_a::uuid, ARRAY['AD Tres']), '');

-- B4: o menor ad_id COM miniatura (como a busca antiga, ordenada por ad_id).
SELECT pg_temp.expect('B4.menor-ad-id-com-miniatura', pg_temp.ids(:u_a::uuid, ARRAY['AD Um']), 't210-a4');

-- B6: objeto inteiro, nos tipos do PostgREST (data ISO em UTC).
SELECT pg_temp.expect('B6.objeto',
  (SELECT public.cached_thumbs_by_ad_names(:u_a::uuid, ARRAY['AD Um'])
     = jsonb_build_array(jsonb_build_object('ad_id', 't210-a4', 'ad_name', 'AD Um',
         'thumb_storage_path', 'p/um-4', 'thumb_cached_at', '2026-11-09T23:00:00+00:00',
         'thumb_source_url', 'https://src/4')))::text,
  'true');

-- B7: 1.200 nomes voltam todos — um valor jsonb, sem o teto de 1.000 linhas.
SELECT pg_temp.expect('B7.mil-e-duzentos',
  (SELECT jsonb_array_length(public.cached_thumbs_by_ad_names(:u_mil::uuid,
     (SELECT array_agg('N' || lpad(i::text, 5, '0')) FROM generate_series(1, 1200) i)))::text),
  '1200');

-- B8: só service_role executa. Sob a RLS de `ads` o planejador não usa a chave do nome no
-- índice (lower/btrim não são LEAKPROOF) e varre o silo por nome — 45 s no laboratório.
-- Dono postgres primeiro: só assim o default dá EXECUTE a authenticated, como em produção.
SELECT pg_temp.expect('B8.dono-postgres',
  (SELECT proowner::regrole::text FROM pg_proc
   WHERE oid = 'public.cached_thumbs_by_ad_names(uuid, text[])'::regprocedure), 'postgres');
SELECT pg_temp.expect('B8.anon-nao-executa',
  has_function_privilege('anon', 'public.cached_thumbs_by_ad_names(uuid, text[])', 'execute')::text, 'false');
SELECT pg_temp.expect('B8.authenticated-nao-executa',
  has_function_privilege('authenticated', 'public.cached_thumbs_by_ad_names(uuid, text[])', 'execute')::text, 'false');
-- (outro papel não executa as funções pg_temp: o valor sai por \gset e é conferido depois)
SET LOCAL ROLE service_role;
SELECT public.cached_thumbs_by_ad_names(:u_a::uuid, ARRAY['AD Um']) -> 0 ->> 'ad_id' AS b8_servico \gset
RESET ROLE;
SELECT pg_temp.expect('B8.service-role-executa', :'b8_servico', 't210-a4');

-- B9: NULL, vazio, só espaço e o mesmo nome em outra caixa não quebram nem duplicam.
SELECT pg_temp.expect('B9.entrada-suja',
  pg_temp.ids(:u_a::uuid, ARRAY[NULL, '', '   ', 'AD Um', 'AD Um', 'ad um', ' AD UM ']), 't210-a4');

-- ===========================================================================
-- A. DIFERENCIAL CONTRA O CAMINHO ANTIGO — todo silo, real e sintético
--
-- Antigo, em Python: passo 1 = anúncios com miniatura cujo nome é EXATAMENTE um dos pedidos,
-- por ad_id, o primeiro de cada chave; passo 2 = para as chaves que faltaram, os primeiros
-- 20 mil anúncios com miniatura do silo por ad_id, o primeiro de cada chave. (A chave do
-- Python é casefold, emulada aqui com lower: a diferença está no cabeçalho da 210.)
-- Pedido por silo: todo nome do silo (cortado), menos os 50 dos anúncios mais novos, que vão
-- em MAIÚSCULAS (o passo 1 não os acha; a varredura só se estiverem nos 20 mil primeiros)
-- + 50 que não existem + 200 de outros silos.
-- ===========================================================================
CREATE TEMP TABLE t_pedido AS
WITH u AS (SELECT DISTINCT user_id FROM public.ads),
novos AS (
  SELECT u.user_id, n.nome FROM u CROSS JOIN LATERAL (
    SELECT DISTINCT pg_temp.corta(a.ad_name) nome FROM (
      SELECT a.ad_name FROM public.ads a
      WHERE a.user_id = u.user_id AND pg_temp.corta(a.ad_name) <> '' AND upper(pg_temp.corta(a.ad_name)) <> pg_temp.corta(a.ad_name)
      ORDER BY a.ad_id DESC LIMIT 50) a) n)
SELECT u.user_id,
  (SELECT array_agg(DISTINCT n) FROM (
     SELECT pg_temp.corta(a.ad_name) n FROM public.ads a WHERE a.user_id = u.user_id AND pg_temp.corta(a.ad_name) <> ''
       AND pg_temp.chave(a.ad_name) NOT IN (SELECT lower(nome) FROM novos WHERE novos.user_id = u.user_id)
     UNION SELECT upper(nome) FROM novos WHERE novos.user_id = u.user_id
     UNION SELECT 'nao-existe-' || g FROM generate_series(1, 50) g
     UNION (SELECT pg_temp.corta(a.ad_name) FROM public.ads a
              WHERE a.user_id <> u.user_id AND pg_temp.corta(a.ad_name) <> '' LIMIT 200)) t) AS nomes
FROM u;

CREATE TEMP TABLE t_dif AS
SELECT p.user_id, x.k, x.antigo, x.novo, x.fim_da_janela
FROM t_pedido p
CROSS JOIN LATERAL (
  WITH alvo AS (SELECT DISTINCT pg_temp.chave(n) k FROM unnest(p.nomes) n),
  com_miniatura AS (
    SELECT a.ad_id, a.ad_name, a.thumb_storage_path FROM public.ads a
    WHERE a.user_id = p.user_id AND a.thumb_storage_path IS NOT NULL),
  passo1 AS (
    SELECT DISTINCT ON (pg_temp.chave(c.ad_name)) pg_temp.chave(c.ad_name) k, c.ad_id
    FROM com_miniatura c
    WHERE c.ad_name = ANY (p.nomes) AND pg_temp.corta(c.thumb_storage_path) <> ''
      AND pg_temp.chave(c.ad_name) IN (SELECT k FROM alvo)
    ORDER BY 1, c.ad_id),
  janela AS (SELECT * FROM com_miniatura ORDER BY ad_id LIMIT 20000),
  passo2 AS (
    SELECT DISTINCT ON (pg_temp.chave(j.ad_name)) pg_temp.chave(j.ad_name) k, j.ad_id
    FROM janela j
    WHERE pg_temp.corta(j.thumb_storage_path) <> ''
      AND pg_temp.chave(j.ad_name) IN (SELECT k FROM alvo)
      AND pg_temp.chave(j.ad_name) NOT IN (SELECT k FROM passo1)
    ORDER BY 1, j.ad_id),
  antigo AS (SELECT * FROM passo1 UNION ALL SELECT * FROM passo2),
  novo AS (
    SELECT pg_temp.chave(e->>'ad_name') k, e->>'ad_id' ad_id
    FROM jsonb_array_elements(public.cached_thumbs_by_ad_names(p.user_id, p.nomes)) e)
  SELECT coalesce(o.k, n.k) k, o.ad_id antigo, n.ad_id novo,
         (SELECT max(ad_id) FROM janela) fim_da_janela
  FROM antigo o FULL JOIN novo n ON n.k = o.k
) x;

-- A1: o que o caminho antigo achava, o novo acha igual (mesmo anúncio).
SELECT pg_temp.expect('A1.antigo-achava-e-novo-diverge',
  (SELECT count(*)::text FROM t_dif WHERE antigo IS NOT NULL AND novo IS DISTINCT FROM antigo), '0');
-- A2: o que só o novo acha está além da janela de 20 mil da varredura antiga (o antigo
-- reenviava essas miniaturas ao Storage sem precisar).
SELECT pg_temp.expect('A2.so-o-novo-acha-fora-da-janela',
  (SELECT count(*)::text FROM t_dif WHERE antigo IS NULL AND novo <= fim_da_janela), '0');

-- Guardas contra o teste vazio ou trivial.
SELECT pg_temp.expect('A.tem-silo-e-chave-para-comparar',
  (SELECT (count(DISTINCT user_id) >= 5 AND count(*) FILTER (WHERE antigo IS NOT NULL) > 1000)::text FROM t_dif), 'true');
-- A2 só prova algo se houver chave achada só pelo novo (o silo grande passa de 20 mil).
SELECT pg_temp.expect('A.tem-chave-alem-da-janela',
  (SELECT (count(*) FILTER (WHERE antigo IS NULL AND novo IS NOT NULL) >= 1)::text FROM t_dif), 'true');

SELECT '210 OK — ' || count(DISTINCT user_id) || ' silos, '
       || count(*) FILTER (WHERE antigo IS NOT NULL) || ' nomes iguais ao antigo, '
       || count(*) FILTER (WHERE antigo IS NULL) || ' achados só pelo novo (além da janela de 20 mil)' AS resultado
FROM t_dif;

ROLLBACK;
