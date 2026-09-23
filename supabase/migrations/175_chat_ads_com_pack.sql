-- ===========================================================================
-- 175. chat.ads ganha pack_id e pack (como ad_daily).
--
-- O grao da view SEMPRE foi pack x variacao (uma linha por par do escopo), mas ela
-- nao dizia de qual pack era a linha. Duas consequencias, vistas em 22/09:
--   1. O modelo filtra `ads` por `pack` (e o padrao das outras tabelas) e a consulta
--      falha com 42703 — uma volta a mais em toda pergunta que recorta por pack.
--   2. Numa conversa com dois packs que compartilham um anuncio, esse anuncio aparece
--      duas vezes, identicas, e `count(*)` conta dobrado. Hoje e LATENTE: em 22/09,
--      nenhum anuncio estava em dois packs existentes (os 3.235 com mais de um id em
--      `ads.pack_ids` apontam para packs ja apagados). Mas nada impede que aconteca.
--
-- Com as colunas, as duas linhas passam a dizer de onde vem cada uma, e o dicionario
-- manda contar anuncio entre packs com `count(distinct ad_id)`.
--
-- O nome do pack vem pelo MESMO par (pack, dono) do escopo — como chat_open_scope —,
-- entao pack compartilhado mostra o nome que o dono deu.
--
-- Colunas mudam de posicao: DROP + CREATE (nada depende da view; conferido em 21/09).
-- O resto da view e o da 178 (aplicada antes desta, como 174), byte a byte.
--
-- Rollback: 175_rollback.sql (volta a definicao da 178).
-- ===========================================================================
BEGIN;

DROP VIEW chat.ads;

CREATE VIEW chat.ads AS
SELECT
  s.pack_id,
  pk.name              AS pack,
  a.ad_id,
  k.nome               AS anuncio,   -- mesma chave do Manager e de ad_daily
  a.campaign_id,
  a.campaign_name      AS campanha,
  a.adset_id,
  a.adset_name         AS conjunto,
  a.account_id         AS conta,
  acc.currency         AS moeda,
  a.effective_status   AS status,
  a.meta_created_time  AS criado_em,
  mt.tipo_midia,
  tx.copies,
  tx.headlines,
  coalesce(tr.tem_transcricao, false) AS tem_transcricao,
  '/manager?drill=a:' || chat.urlencode(k.nome) AS url_hookify
FROM chat.scope() s
JOIN public.ads a
  ON a.user_id = s.owner_id AND a.pack_ids @> ARRAY[s.pack_id]
JOIN public.packs pk ON pk.id = s.pack_id AND pk.user_id = s.owner_id
LEFT JOIN public.ad_accounts acc ON acc.user_id = a.user_id AND acc.id = a.account_id
CROSS JOIN LATERAL (
  SELECT coalesce(nullif(a.ad_name, ''), a.ad_id) AS nome,
         ARRAY(SELECT DISTINCT o.owner_id FROM chat.scope() o) AS owners
) k
-- Texto do anuncio: a lista do criativo dinamico; senao o texto do simples; senao NULL.
CROSS JOIN LATERAL (
  SELECT
    coalesce(
      (SELECT array_agg(btrim(e.v ->> 'text') ORDER BY e.ord)
         FROM jsonb_array_elements(
                CASE WHEN jsonb_typeof(a.creative #> '{asset_feed_spec,bodies}') = 'array'
                     THEN a.creative #> '{asset_feed_spec,bodies}' END) WITH ORDINALITY e(v, ord)
        WHERE btrim(coalesce(e.v ->> 'text', '')) <> ''),
      CASE WHEN btrim(coalesce(a.creative ->> 'body', '')) <> ''
           THEN ARRAY[btrim(a.creative ->> 'body')] END
    ) AS copies,
    coalesce(
      (SELECT array_agg(btrim(e.v ->> 'text') ORDER BY e.ord)
         FROM jsonb_array_elements(
                CASE WHEN jsonb_typeof(a.creative #> '{asset_feed_spec,titles}') = 'array'
                     THEN a.creative #> '{asset_feed_spec,titles}' END) WITH ORDINALITY e(v, ord)
        WHERE btrim(coalesce(e.v ->> 'text', '')) <> ''),
      CASE WHEN btrim(coalesce(a.creative ->> 'title', '')) <> ''
           THEN ARRAY[btrim(a.creative ->> 'title')] END
    ) AS headlines
) tx
-- tipo de midia e transcricao por NOME, entre os donos do escopo, como na v145
LEFT JOIN LATERAL (
  SELECT CASE max(CASE x.media_type WHEN 'video' THEN 2 WHEN 'image' THEN 1 END)
           WHEN 2 THEN 'video' WHEN 1 THEN 'image' END AS tipo_midia
  FROM public.ads x
  WHERE x.user_id = ANY (k.owners) AND x.ad_name = k.nome
) mt ON true
LEFT JOIN LATERAL (
  SELECT bool_or(t.status = 'completed') AS tem_transcricao
  FROM public.ad_transcriptions t
  WHERE t.user_id = ANY (k.owners) AND t.ad_name = k.nome
) tr ON true;

COMMENT ON VIEW chat.ads IS
  'Inventario: 1 linha por pack x variacao (ad_id). Entre packs, conte anuncio com count(distinct ad_id). copies/headlines sao LISTAS; NULL = texto nao guardado.';

GRANT SELECT ON chat.ads TO chat_readonly;

DO $$
BEGIN
  IF NOT has_table_privilege('chat_readonly', 'chat.ads', 'SELECT') THEN
    RAISE EXCEPTION '175 abortada: chat_readonly perdeu SELECT em chat.ads';
  END IF;
  IF (SELECT string_agg(column_name, ',' ORDER BY ordinal_position) FROM information_schema.columns
       WHERE table_schema = 'chat' AND table_name = 'ads' AND ordinal_position <= 3) <> 'pack_id,pack,ad_id' THEN
    RAISE EXCEPTION '175 abortada: pack_id/pack nao sao as primeiras colunas';
  END IF;
END $$;

COMMIT;
