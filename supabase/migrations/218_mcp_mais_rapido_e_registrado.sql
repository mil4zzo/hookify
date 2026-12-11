-- 218: MCP mais rápido e registrado.
--
-- 1. chat.ad_daily sem a LATERAL de leads/MQL. A LATERAL abria os arrays de notas em TODA
--    linha, até numa soma de gasto que não usa lead nenhum. Agora cada coluna (leads,
--    leadscore_soma, mql) é uma subconsulta própria: a pergunta que não usa a coluna não a
--    calcula, e linha sem lead (77% no EI.31) nem abre o array. Mesmas colunas, mesmos
--    tipos, mesma ordem (CREATE OR REPLACE mantém o GRANT).
--    Lab, 10/12, 9 packs EI.31 (55 mil linhas), 3 rodadas quentes:
--      campanha x dia (gasto)   ~300 ms -> ~105 ms
--      campanha (CPR)           ~310 ms -> ~100 ms
--      anúncio (leads + mql)    ~1,2 s  -> ~1,25 s (empate; o custo ali é o agregado sum(mql))
--    Diferencial: as 28 colunas, linha a linha (EXCEPT ALL nos dois sentidos), com corte de
--    MQL ligado: 0 diferenças.
--    NÃO entrou índice de cobertura: com as colunas que as perguntas usam (arrays de
--    evento incluídos) ele teria quase o tamanho da tabela e leria ~1,5x menos páginas.
--    Volta à mesa quando o registro da parte 2 mostrar quais colunas as consultas leem.
--
-- 2. mcp_calls guarda O QUE foi pedido (`input`: os argumentos da ferramenta sem `packs`,
--    cortados em 4000 caracteres) e se a chamada conta na cota diária (`counts_quota`).
--    Falha nossa (sandbox ocupado/indisponível, erro interno) não come cota: em 10/12, 42
--    das 142 chamadas foram "ocupado". O backend lê as duas colunas: esta migration vai
--    ANTES do deploy do backend.

BEGIN;

CREATE OR REPLACE VIEW chat.ad_daily AS
SELECT
  s.pack_id,
  p.name                                   AS pack,
  d.account_id                             AS conta,
  acc.currency                             AS moeda,
  d.campaign_id,
  d.adset_id,
  d.ad_id,
  -- "Anuncio" e o NOME, com a MESMA chave da aba Criativos do Manager (v145,
  -- group_by='ad_name'): sem nome, vira o proprio ad_id. Com o nome cru,
  -- `group by anuncio` juntaria todos os sem nome num balaio so e divergiria da tela.
  coalesce(nullif(d.ad_name, ''), d.ad_id) AS anuncio,
  -- Tipo de midia DESTA variacao (ad_id). O formato do NOME (video > imagem entre as
  -- copias, a regra da v145) mora em chat.ads.
  -- `nullif(..., 'unknown')`: public.ads guarda 'unknown' para quem nao foi classificado,
  -- mas as duas views do chat prometem 'video' | 'image' | NULL, e o dicionario ensina o
  -- modelo a ler NULL como "formato desconhecido". Sem isto, `tipo_midia is null` deixava
  -- de achar qualquer linha e `tipo_midia <> 'image'` mudava de significado.
  nullif(amt.media_type, 'unknown')        AS tipo_midia,
  d.date                                   AS dia,
  d.spend,
  d.impressions,
  d.clicks,
  d.inline_link_clicks,
  d.lpv,
  -- Colunas de VIDEO saem NULL em anuncio de IMAGEM: a Meta as vezes manda plays num
  -- anuncio de imagem (na copia de producao de 08/09, 82 anuncios e 572 linhas-dia).
  -- A trava e por VARIACAO (ad_id), a mesma da RPC do Manager desde a 170: num nome
  -- misturado (a peca rodando como video e como estatico) a metrica de video sai so das
  -- variacoes de video, e num grupo misto (campanha) o play espurio sai do denominador
  -- de todo mundo. NULL e "nao se aplica" em toda formula do dicionario.
  CASE WHEN amt.media_type = 'image' THEN NULL ELSE d.plays END                              AS plays,
  CASE WHEN amt.media_type = 'image' THEN NULL ELSE d.thruplays END                          AS thruplays,
  d.reach,
  -- numeradores ponderados: toda razao do dicionario e sum(x_wsum)/sum(base),
  -- exatamente como per_ad/grp na v145
  CASE WHEN amt.media_type = 'image' THEN NULL ELSE (d.hook_value * d.plays)::numeric END        AS hook_wsum,
  CASE WHEN amt.media_type = 'image' THEN NULL ELSE (d.hold_rate * d.plays)::numeric END         AS hold_wsum,
  CASE WHEN amt.media_type = 'image' THEN NULL ELSE (d.video_watched_p50 * d.plays)::numeric END AS p50_wsum,
  CASE WHEN amt.media_type = 'image' THEN NULL ELSE (d.video_watched_p75 * d.plays)::numeric END AS p75_wsum,
  CASE WHEN amt.media_type = 'image' THEN NULL ELSE (d.scroll_stop_value * d.plays)::numeric END AS scroll_stop_wsum,
  (d.frequency * d.impressions)::numeric         AS freq_wsum,
  -- leads/MQL do histograma (lead_scores x lead_qtys), uma subconsulta por coluna: o
  -- planner so roda a que a pergunta usa (a LATERAL de antes rodava em toda linha, ate numa
  -- soma de gasto: 3x o tempo, lab 10/12). Array vazio (77% das linhas) nem abre o unnest.
  CASE WHEN cardinality(d.lead_qtys) = 0 THEN 0::bigint ELSE
    (SELECT coalesce(sum(q), 0)::bigint
       FROM unnest(d.lead_scores, d.lead_qtys) AS x(sc, q)) END     AS leads,
  CASE WHEN cardinality(d.lead_qtys) = 0 THEN 0::numeric ELSE
    (SELECT coalesce(sum(sc * q), 0)::numeric
       FROM unnest(d.lead_scores, d.lead_qtys) AS x(sc, q)) END     AS leadscore_soma,
  -- (195) `mql` e (pack, leads >= o corte DESTE pack): so se soma, e `sum(mql)`
  -- (chat.sum) aplica a regra unica do corte ao conjunto de packs somado.
  ROW(s.pack_id,
      CASE WHEN cardinality(d.lead_qtys) = 0 THEN 0::bigint ELSE
        (SELECT coalesce(sum(q) FILTER (WHERE sc >= p.mql_leadscore_min), 0)::bigint
           FROM unnest(d.lead_scores, d.lead_qtys) AS x(sc, q)) END)::chat.mql AS mql,
  -- evento do setup por posicao no array (identico a `results` na v145)
  coalesce(d.conv_values[array_position(d.conv_key_ids, s.conv_key_id)], 0)::numeric AS resultados
FROM chat.scope() s
JOIN public.ad_performance_daily d
  ON d.user_id = s.owner_id AND d.pack_id = s.pack_id
 AND d.date >= s.fence_start AND d.date <= s.fence_stop
JOIN public.packs p ON p.id = s.pack_id
LEFT JOIN public.ad_accounts acc ON acc.user_id = s.owner_id AND acc.id = d.account_id
-- Tipo de midia da variacao, pelo mesmo lookup que a RPC do Manager usa (passo 4 da
-- v170): indice de cobertura ads_user_ad_status_mt_idx, sem tocar na tabela. A primeira
-- versao resolvia o formato do NOME por linha (LATERAL, 77 mil vezes) e uma pergunta de
-- hook levou 16,6 s, acima do limite de 10 s do sandbox (medido no lab, 2026-09-14).
LEFT JOIN public.ads amt ON amt.user_id = d.user_id AND amt.ad_id = d.ad_id;


ALTER TABLE public.mcp_calls
  ADD COLUMN IF NOT EXISTS input text CHECK (char_length(input) <= 4000),
  ADD COLUMN IF NOT EXISTS counts_quota boolean NOT NULL DEFAULT true;

COMMIT;
