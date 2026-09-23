-- ===========================================================================
-- 176. chat.tags — as tags dos anuncios, visiveis ao chat.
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
-- criativos de packs que o convidado nao ve; sem o EXISTS, o nome desses criativos
-- (e as tags deles) vazariam para quem so recebeu um pack. O EXISTS vai por
-- `ads (user_id)` + GIN de `pack_ids`, como chat.ads.
--
-- 1 linha por anuncio x tag. `anuncio` e a mesma chave de ad_daily e ads.
--
-- Rollback: 176_rollback.sql.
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
WHERE EXISTS (
  SELECT 1
  FROM chat.scope() s
  JOIN public.ads a
    ON a.user_id = s.owner_id AND a.pack_ids @> ARRAY[s.pack_id]
  WHERE a.ad_name = atg.ad_name
);

GRANT SELECT ON chat.tags TO chat_readonly;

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
END $$;

COMMIT;
