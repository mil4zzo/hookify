-- 209: o escopo dos pais (campanhas e conjuntos) sai dos ids que vieram da Meta, numa
-- chamada só, e não mais do silo inteiro do usuário.
--
-- ACHADO (produção, 06/12): todo refresh de pack e todo sync de status ao focar passam por
-- `upsert_parent_entities`, que lia o banco em duas etapas para gravar os pais de UMA conta:
--   1. `present_parent_ids(p_user_id)` (151): TODOS os pares campanha/conjunto do usuário.
--      No maior silo são 102 mil anúncios de 12 contas: 2.782 páginas, 72 ms quente e ~2 s
--      frio, para responder sobre a conta do pack. ~10 mil chamadas desde 16/09, ~2.000 s.
--   2. As linhas atuais de `parent_entities` desses pais, em lotes de 200 ids pela URL:
--      43 idas ao banco por sync na maior conta (~90 mil chamadas desde 16/09, ~480 s).
--
-- O QUE MUDA: `parent_entities_in_scope(p_user_id, p_campaign_ids, p_adset_ids)` recebe os
-- pais que o edge da Meta trouxe e devolve, numa chamada, um objeto
--   { entity_id: linha atual de parent_entities | null }
-- só com os que têm anúncio importado no silo (o mesmo critério da 151: existe linha em
-- `ads` com aquele campaign_id/adset_id). Presença por sonda no índice, uma por candidato,
-- pela chave (user_id, adset_id) / (user_id, campaign_id). A sonda é `lateral ... limit 1`
-- de propósito: dentro de EXISTS o limit some e o planejador pode trocar as sondas por uma
-- varredura do silo inteiro (o que estava aqui).
--
-- ÍNDICE DE CAMPANHA TROCADO: o da 206 era `(campaign_id) INCLUDE (user_id, ad_id)` — o
-- usuário só como filtro. Uma conta Meta pode estar conectada por vários usuários (a maior
-- de produção está em 3 silos), e aí a sonda de um silo pequeno andava pelos anúncios dos
-- OUTROS silos naquela campanha, com ida à tabela para checar visibilidade logo depois de
-- um refresh do vizinho. Laboratório, silo de 1,5 mil anúncios numa conta com 23 mil do
-- vizinho, vizinho recém-gravado: 54 mil páginas e 753 ms (o caminho antigo: 170 ms). Com
-- `(user_id, campaign_id) INCLUDE (ad_id)`: 17 mil acessos quase todos repetidos (raiz da
-- árvore), 4 lidas do disco, 32 ms. Todo consumidor do índice velho já filtra por usuário
-- (Manager v205 `user_id = any(v_owners)`, toggle de campanha, PostgREST) — conferido nos
-- planos: todos passam a usar o novo, agora sem andar pelos vizinhos.
--
-- POR QUE AGORA DÁ PARA FILTRAR PELOS IDS (a 151 descartou a ideia): o risco era o teto
-- silencioso de 1.000 linhas do PostgREST cortar a resposta. Aqui a resposta é UM valor
-- jsonb, não linhas — não há o que cortar. O teste trava isso com 1.200 pais.
--
-- Medido em produção (corpo da função, quente, candidatos = pais conhecidos da conta):
--   maior conta (2.142 campanhas + 6.447 conjuntos) .. 135 ms numa ida
--     antes: 72 ms (silo inteiro) + 43 idas de ~5 ms ao parent_entities
--   conta de 254 + 794 ................................ 20 ms (antes 72 ms + 6 idas)
--   conta pequena (1 + 3) .............................. 0,2 ms (antes 72 ms + 1 ida)
-- Candidato sem anúncio (campanha antiga que o edge traz) custa uma sonda vazia.
--
-- SECURITY INVOKER, como a 151: com o JWT do usuário a RLS de `ads` e de
-- `parent_entities` vale; o service role (pack compartilhado, silo do dono) usa
-- p_user_id como silo explícito.
--
-- COMO APLICAR: `psql -f`, SEM `-1` — CONCURRENTLY não roda dentro de transação (a função
-- vem depois, no seu BEGIN/COMMIT). O índice novo nasce antes de o velho sair. Se a criação
-- falhar no meio sobra um índice INVALID: conferir `indisvalid` em pg_index e, se falso,
-- `DROP INDEX CONCURRENTLY ads_user_campaign_ad_idx` e reaplicar.
-- `present_parent_ids` FICA: o backend em produção a chama até o deploy. Sai numa limpeza.
-- MIGRATION ANTES DO DEPLOY. Volta atrás: 209_rollback.sql (o backend antigo não usa esta).

CREATE INDEX CONCURRENTLY IF NOT EXISTS ads_user_campaign_ad_idx
  ON public.ads USING btree (user_id, campaign_id) INCLUDE (ad_id);
DROP INDEX CONCURRENTLY IF EXISTS public.ads_campaign_user_ad_idx;

BEGIN;

CREATE FUNCTION public.parent_entities_in_scope(p_user_id uuid, p_campaign_ids text[], p_adset_ids text[])
RETURNS jsonb
LANGUAGE sql STABLE SECURITY INVOKER SET search_path TO '' AS $$
  with escopo as (
    select c.id
    from unnest(p_campaign_ids) as c(id)
    cross join lateral (
      select 1 from public.ads a
      where a.user_id = p_user_id and a.campaign_id = c.id
      limit 1
    ) tem
    union
    select s.id
    from unnest(p_adset_ids) as s(id)
    cross join lateral (
      select 1 from public.ads a
      where a.user_id = p_user_id and a.adset_id = s.id
      limit 1
    ) tem
  )
  select coalesce(jsonb_object_agg(e.id, case when pe.entity_id is null then null else jsonb_build_object(
           'level', pe.level, 'account_id', pe.account_id, 'campaign_id', pe.campaign_id,
           'daily_budget', pe.daily_budget, 'lifetime_budget', pe.lifetime_budget,
           'budget_mode', pe.budget_mode, 'effective_status', pe.effective_status,
           'end_time', pe.end_time) end), '{}'::jsonb)
  from escopo e
  left join public.parent_entities pe on pe.user_id = p_user_id and pe.entity_id = e.id;
$$;

COMMENT ON FUNCTION public.parent_entities_in_scope(uuid, text[], text[]) IS
  'Dos pais candidatos (vindos do edge da Meta), os que têm anúncio importado no silo, com a '
  'linha atual de parent_entities (null = ainda não existe). Um valor jsonb: sem teto de '
  '1.000 linhas. Escopo de upsert_parent_entities; substitui present_parent_ids. Ver 209.';

REVOKE ALL ON FUNCTION public.parent_entities_in_scope(uuid, text[], text[]) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.parent_entities_in_scope(uuid, text[], text[]) TO authenticated, service_role;

COMMIT;
