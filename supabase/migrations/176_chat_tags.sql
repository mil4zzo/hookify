-- ===========================================================================
-- 176. chat.tags (as tags dos anuncios) e o intervalo de atividade em chat.ads.
--
-- PARTE 1 — chat.tags
--
-- Ate aqui o chat nao enxergava tag nenhuma: nem para responder "como foram os
-- anuncios com a tag Vencedor?", nem para aplicar um criterio de validacao que usa
-- tag (o criterio inteiro caia para o corte padrao). As tags sao do CRIATIVO, pelo
-- nome (`ad_tags.ad_name`), e e assim que a tela as le.
--
-- MESMA REGRA DA RPC DO MANAGER (v139 em diante: tags do SILO DO PACK): valem as tags
-- de TODOS os donos dos packs da conversa, casadas pelo nome — em pack compartilhado,
-- quem pergunta ve as tags que o dono deu, como na tela.
--
-- ESCOPO: so nomes que existem nos packs da conversa. O dono pode ter tagueado
-- criativos de packs que o convidado nao ve; sem o filtro por nome, o nome desses criativos
-- (e as tags deles) vazariam para quem so recebeu um pack. O filtro vai por
-- `ads (user_id)` + GIN de `pack_ids`, como chat.ads.
--
-- 1 linha por anuncio x tag. `anuncio` e a mesma chave de ad_daily e ads.
--
-- PARTE 2 — chat.ads ganha `ativo_de` / `ativo_ate`
-- A tela conta, em cada criativo, as variacoes que ENTREGARAM no periodo e tambem as
-- que estavam entregaveis no periodo SEM entregar (ad_pack_inventory, v155). O chat nao
-- via o inventario: "quais criativos estao ativos" dava menos que a tela (no lab, 36
-- contra 42 num pack) e "anuncios ativos sem entrega" nao tinha como ser respondida
-- recortada por periodo. Com o intervalo, a regra da tela vira SQL: a variacao pertence
-- ao periodo se entregou nele OU se `ativo_de <= fim and ativo_ate >= inicio`.
-- As colunas entram no FIM (CREATE OR REPLACE aceita acrescentar); o resto da view e o
-- da 175, byte a byte.
--
-- Rollback: 176_rollback.sql (tira a view de tags e volta chat.ads a 175).
-- ===========================================================================
BEGIN;

CREATE VIEW chat.tags AS
SELECT
  atg.ad_name AS anuncio,
  t.id        AS tag_id,
  t.name      AS tag
FROM (SELECT DISTINCT o.owner_id FROM chat.scope() o) own
JOIN public.ad_tags atg ON atg.user_id = own.owner_id
JOIN public.tags t ON t.id = atg.tag_id AND t.user_id = atg.user_id
-- `(... IN (...)) IS TRUE`, e nao um IN/EXISTS solto: solto, o planner o achata numa
-- semi-juncao e, com a estimativa de 5 pares de chat.scope(), escolhe laco aninhado —
-- os ~16 mil anuncios do escopo relidos para CADA tag (0,75 s com 10 packs no lab).
-- Dentro de uma expressao ele nao achata: vira um SubPlan com hash, montado uma vez.
-- (Sondar o indice de nome por tag foi pior: 9,8 s, cada nome le dezenas de linhas.)
WHERE (atg.ad_name IN (
  SELECT a.ad_name
  FROM chat.scope() s
  JOIN public.ads a
    ON a.user_id = s.owner_id AND a.pack_ids @> ARRAY[s.pack_id]
)) IS TRUE;

GRANT SELECT ON chat.tags TO chat_readonly;

CREATE OR REPLACE VIEW chat.ads AS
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
  '/manager?drill=a:' || chat.urlencode(k.nome) AS url_hookify,
  -- (176) intervalo em que a variacao esteve ENTREGAVEL neste pack (inventario da Meta).
  -- NULL = nunca apareceu no inventario do pack (entrou por ter entrega).
  inv.first_active_date AS ativo_de,
  inv.last_active_date  AS ativo_ate
FROM chat.scope() s
JOIN public.ads a
  ON a.user_id = s.owner_id AND a.pack_ids @> ARRAY[s.pack_id]
JOIN public.packs pk ON pk.id = s.pack_id AND pk.user_id = s.owner_id
LEFT JOIN public.ad_accounts acc ON acc.user_id = a.user_id AND acc.id = a.account_id
-- (176) pela PK (user_id, pack_id, ad_id): uma linha no maximo
LEFT JOIN public.ad_pack_inventory inv
  ON inv.user_id = s.owner_id AND inv.pack_id = s.pack_id AND inv.ad_id = a.ad_id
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

GRANT SELECT ON chat.ads TO chat_readonly;

DO $$
BEGIN
  IF NOT has_table_privilege('chat_readonly', 'chat.tags', 'SELECT') THEN
    RAISE EXCEPTION '176 abortada: chat_readonly sem SELECT em chat.tags';
  END IF;
  -- o papel continua sem ler as tabelas de origem: a view e a unica porta
  IF has_table_privilege('chat_readonly', 'public.ad_tags', 'SELECT')
     OR has_table_privilege('chat_readonly', 'public.tags', 'SELECT') THEN
    RAISE EXCEPTION '176 abortada: chat_readonly le public.ad_tags/public.tags direto';
  END IF;
  IF (SELECT string_agg(column_name, ',' ORDER BY ordinal_position) FROM information_schema.columns
       WHERE table_schema = 'chat' AND table_name = 'ads' AND column_name IN ('ativo_de', 'ativo_ate')) <> 'ativo_de,ativo_ate' THEN
    RAISE EXCEPTION '176 abortada: chat.ads sem ativo_de/ativo_ate';
  END IF;
  IF has_table_privilege('chat_readonly', 'public.ad_pack_inventory', 'SELECT') THEN
    RAISE EXCEPTION '176 abortada: chat_readonly le public.ad_pack_inventory direto';
  END IF;
END $$;

COMMIT;
