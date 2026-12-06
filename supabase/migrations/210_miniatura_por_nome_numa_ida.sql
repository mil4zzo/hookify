-- 210: a miniatura já cacheada de cada nome sai numa ida, uma linha por nome.
--
-- ACHADO (produção, 06/12): a consulta que MAIS gastou banco desde 16/09 é a busca de
-- miniaturas por nome que todo refresh de pack faz (`get_cached_thumbs_by_ad_names`):
--   passo 1, nomes exatos pelo PostgREST: 8.313 chamadas, 5.441 s, 654 ms e 12.465 páginas
--     por chamada. Um nome tem ~24 anúncios (120 mil anúncios com miniatura para 4.972
--     nomes); a consulta trazia TODOS, ordenava por ad_id e paginava por OFFSET (cada página
--     refazia o trabalho das anteriores) — para usar UM por nome.
--   passo 2, varredura de até 20 mil anúncios com miniatura atrás de variante de
--     maiúscula/espaço: 7.698 chamadas, 1.679 s. Rodava sempre que algum nome não tinha
--     miniatura — o normal para criativo novo. Em 06/12 nenhum dos 4.972 nomes com
--     miniatura tinha variante de caixa ou espaço: a varredura procurava o que não existe.
--
-- O QUE MUDA
--   1. Índice (user_id, chave do nome, ad_id), chave = lower(btrim(ad_name, <os 29 brancos
--      que o str.strip() do Python corta>)): acha cada nome pela chave, já em ordem de
--      ad_id — o primeiro com miniatura encerra a busca do nome.
--   2. `cached_thumbs_by_ad_names(p_user_id, p_ad_names)`: um jsonb [{ad_id, ad_name,
--      thumb_storage_path, thumb_cached_at, thumb_source_url}], uma linha por nome com
--      miniatura (o menor ad_id, como o passo 1 escolhia). Um valor só: sem o teto de 1.000
--      linhas do PostgREST. Exato e variante de caixa/espaço numa busca só — o passo 2 some.
--   3. Sai `ads_thumb_cached_at_idx`: 0 leituras desde 16/09 (pg_stat_user_indexes), nenhum
--      consumidor no código, e era mantido a cada miniatura gravada. Compensa o índice novo.
--
-- SÓ service_role EXECUTA (revisão adversarial): para quem passa pela RLS de `ads`, o
-- `lower()`/`btrim()` não é LEAKPROOF e o planejador não usa a chave do nome no índice —
-- varre o silo inteiro por nome. Laboratório, 300 nomes no silo de 56 mil anúncios: 41 ms e
-- 1,2 mil páginas como service_role; 45 s e 6,6 milhões de páginas com o JWT do próprio dono.
-- O único chamador é o backend com a chave de serviço (BYPASSRLS).
--
-- Diferença aceita contra a varredura antiga: a chave do Python é strip().casefold(). O
-- corte é o MESMO conjunto do strip() (29 caracteres, gerado de str.isspace) — um branco
-- que só o Python cortasse faria o nome nunca achar a miniatura e reenviá-la a cada
-- refresh. Sobra lower × casefold (ß/ss): quando duas grafias coexistem, a que não tem
-- miniatura própria a reenvia UMA vez (ao mesmo caminho do Storage) e passa a ter. Em
-- 06/12: 0 de 3.577 nomes com branco nas pontas, nenhuma colisão de caixa.
--
-- COMO APLICAR: `psql -v ON_ERROR_STOP=1 -f`, SEM `-1` (CONCURRENTLY não roda em
-- transação). Índice que falhe no meio fica INVALID e a transação da função recusa seguir:
-- `DROP INDEX CONCURRENTLY public.ads_user_name_key_ad_idx` e reaplicar.
-- MIGRATION ANTES DO DEPLOY. Volta atrás: 210_rollback.sql, só depois de voltar o backend.

-- O conjunto de corte tem de ser IDÊNTICO no índice e na função, senão o índice não casa.
CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_user_name_key_ad_idx
  ON public.ads USING btree (user_id, lower(btrim(ad_name, E'\t\n\u000B\f\r\u001C\u001D\u001E\u001F \u0085\u00A0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200A\u2028\u2029\u202F\u205F\u3000')), ad_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_thumb_cached_at_idx;

BEGIN;

-- Sem o índice válido, cada chamada varreria o silo por nome até estourar os 8 s.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_index
                 WHERE indexrelid = to_regclass('public.ads_user_name_key_ad_idx') AND indisvalid) THEN
    RAISE EXCEPTION '210: ads_user_name_key_ad_idx ausente ou INVALID — DROP INDEX CONCURRENTLY e reaplicar';
  END IF;
END $$;

CREATE FUNCTION public.cached_thumbs_by_ad_names(p_user_id uuid, p_ad_names text[])
RETURNS jsonb
LANGUAGE sql STABLE SECURITY INVOKER SET search_path TO '' AS $$
  select coalesce(jsonb_agg(jsonb_build_object(
           'ad_id', t.ad_id, 'ad_name', t.ad_name, 'thumb_storage_path', t.thumb_storage_path,
           'thumb_cached_at', t.thumb_cached_at, 'thumb_source_url', t.thumb_source_url)), '[]'::jsonb)
  from (select distinct lower(btrim(n, E'\t\n\u000B\f\r\u001C\u001D\u001E\u001F \u0085\u00A0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200A\u2028\u2029\u202F\u205F\u3000')) as k
        from unnest(p_ad_names) as n
        where btrim(n, E'\t\n\u000B\f\r\u001C\u001D\u001E\u001F \u0085\u00A0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200A\u2028\u2029\u202F\u205F\u3000') <> '') c
  cross join lateral (
    select a.ad_id, a.ad_name, a.thumb_storage_path, a.thumb_cached_at, a.thumb_source_url
    from public.ads a
    where a.user_id = p_user_id
      and lower(btrim(a.ad_name, E'\t\n\u000B\f\r\u001C\u001D\u001E\u001F \u0085\u00A0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200A\u2028\u2029\u202F\u205F\u3000')) = c.k
      and btrim(coalesce(a.thumb_storage_path, '')) <> ''
    order by a.ad_id
    limit 1
  ) t;
$$;

COMMENT ON FUNCTION public.cached_thumbs_by_ad_names(uuid, text[]) IS
  'Miniatura já cacheada de cada nome (chave lower(btrim)), uma linha por nome, o menor ad_id. '
  'Um valor jsonb: sem teto de 1.000 linhas. Substitui a busca paginada + varredura de '
  'get_cached_thumbs_by_ad_names. Só service_role: sob RLS o índice não é usado. Ver 210.';

-- O default do `postgres` em produção dá EXECUTE a authenticated: tirar explicitamente.
REVOKE ALL ON FUNCTION public.cached_thumbs_by_ad_names(uuid, text[]) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cached_thumbs_by_ad_names(uuid, text[]) TO service_role;

COMMIT;
