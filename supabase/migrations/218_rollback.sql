-- Volta atrás da 218. ANTES: voltar o backend para a versão sem `input`/`counts_quota`
-- (a cota diária filtra por counts_quota; sem a coluna, toda chamada do MCP falha).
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
  -- leads/MQL do histograma (lead_scores x lead_qtys): UMA passada pelos arrays
  -- por linha (lateral), como o leads_by_group da v145.
  -- (195) `mql` e (pack, leads >= o corte DESTE pack): so se soma, e `sum(mql)`
  -- (chat.sum) aplica a regra unica do corte ao conjunto de packs somado.
  h.leads,
  h.leadscore_soma,
  ROW(s.pack_id, h.mql)::chat.mql                                    AS mql,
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
LEFT JOIN public.ads amt ON amt.user_id = d.user_id AND amt.ad_id = d.ad_id
CROSS JOIN LATERAL (
  SELECT coalesce(sum(q), 0)::bigint                                   AS leads,
         coalesce(sum(sc * q), 0)::numeric                             AS leadscore_soma,
         coalesce(sum(q) FILTER (WHERE sc >= p.mql_leadscore_min), 0)::bigint AS mql
  FROM unnest(d.lead_scores, d.lead_qtys) AS x(sc, q)
) h;

ALTER TABLE public.mcp_calls DROP COLUMN IF EXISTS input, DROP COLUMN IF EXISTS counts_quota;

COMMIT;
