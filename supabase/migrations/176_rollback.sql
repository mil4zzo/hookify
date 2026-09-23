-- Rollback da 176: some a view de tags e chat.ads volta a definicao da 175 (sem
-- ativo_de/ativo_ate). O backend volta junto: criteria.py anterior a 176 (o criterio
-- com dimensao consulta `tags` e `ads.ativo_de`).
BEGIN;
DROP VIEW IF EXISTS chat.tags;
DROP VIEW chat.ads;   -- coluna nao sai com CREATE OR REPLACE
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
COMMIT;
