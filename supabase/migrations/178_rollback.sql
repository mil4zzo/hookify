-- Rollback da 178 (aplicada como 174, ver o cabecalho da 178): chat.ads volta a ter `copy` e `headline` como texto unico
-- (definicao identica a da 150). A ferramenta get_creatives do chat precisa voltar
-- junto — ela passou a ler copies/headlines.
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
  a.creative ->> 'body'   AS copy,
  a.creative ->> 'title'  AS headline,
  coalesce(tr.tem_transcricao, false) AS tem_transcricao,
  '/manager?drill=a:' || chat.urlencode(k.nome) AS url_hookify
-- Parte dos 1-5 pares do escopo e cai em ads pelo indice (user_id) + GIN de
-- pack_ids — nunca varre o inventario de todos os usuarios.
FROM chat.scope() s
JOIN public.ads a
  ON a.user_id = s.owner_id AND a.pack_ids @> ARRAY[s.pack_id]
LEFT JOIN public.ad_accounts acc ON acc.user_id = a.user_id AND acc.id = a.account_id
CROSS JOIN LATERAL (
  SELECT coalesce(nullif(a.ad_name, ''), a.ad_id) AS nome,
         ARRAY(SELECT DISTINCT o.owner_id FROM chat.scope() o) AS owners
) k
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
GRANT SELECT ON chat.ads TO chat_readonly;
COMMIT;
