-- ===========================================================================
-- 178. chat.ads: copy e headline viram LISTAS.
--
-- NUMERO: aplicada em producao em 21/09 como 174; renumerada em 23/09 porque o main
-- ganhou uma 174_subpastas em paralelo (o guard de numero recusa duas 174). O banco
-- nao registra o numero; a ORDEM real de aplicacao foi 174(esta) -> 175 -> 176 -> 177.
--
-- Antes: `copy` e `headline` liam `creative ->> 'body'` / `'title'` — o texto do
-- criativo SIMPLES. Criativo dinamico deixa esses campos vazios e poe N variacoes em
-- `creative.asset_feed_spec.bodies[].text` / `.titles[].text`, que o enriquecedor
-- passou a guardar em 20/09 (commit 0d31776 no main). Sem esta migration o chat
-- continuaria sem ver o texto de 63% do inventario mesmo depois da recoleta.
--
-- Agora: `copies text[]` e `headlines text[]`.
--   - dinamico  -> as variacoes, na ordem da Meta (a lista tem precedencia: e o texto
--                  inteiro; quando existem os dois, `body` e so uma delas);
--   - simples   -> lista de um item, o `body` / `title`;
--   - sem texto -> NULL (= "nao tenho o texto", nunca "o anuncio nao tem texto").
-- Lista e nao "a copy": eleger uma de tres inventaria informacao.
--
-- Tipo de coluna muda (text -> text[]), entao e DROP + CREATE; nada depende da view
-- (conferido em producao em 21/09) e o unico grant e SELECT para chat_readonly.
-- Todo o resto da view e o de producao, byte a byte (pg_get_viewdef, 21/09).
--
-- Rollback: 178_rollback.sql.
-- ===========================================================================
BEGIN;

DROP VIEW chat.ads;

CREATE VIEW chat.ads AS
SELECT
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
  'Inventario dos packs do escopo. copies/headlines sao LISTAS (criativo dinamico tem N); NULL = texto nao guardado, nao "anuncio sem texto".';

GRANT SELECT ON chat.ads TO chat_readonly;

-- Prova: o papel do chat le a view, as colunas novas sao listas e as velhas sairam.
DO $$
BEGIN
  IF NOT has_table_privilege('chat_readonly', 'chat.ads', 'SELECT') THEN
    RAISE EXCEPTION '174 abortada: chat_readonly perdeu SELECT em chat.ads';
  END IF;
  IF (SELECT count(*) FROM information_schema.columns
       WHERE table_schema = 'chat' AND table_name = 'ads'
         AND column_name IN ('copies', 'headlines') AND data_type = 'ARRAY') <> 2 THEN
    RAISE EXCEPTION '174 abortada: copies/headlines nao sao text[]';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns
              WHERE table_schema = 'chat' AND table_name = 'ads' AND column_name IN ('copy', 'headline')) THEN
    RAISE EXCEPTION '174 abortada: copy/headline ainda existem';
  END IF;
END $$;

COMMIT;
