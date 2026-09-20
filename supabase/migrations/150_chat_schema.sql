-- ===========================================================================
-- 150. Schema `chat`: o sandbox de SQL do Chat Analista.
--
-- Spec: documentation/chat-analista-design.md (6.2, 6.5) e o passo 2 de
-- documentation/chat-analista-implementacao.md. Pre-requisito: 149 aplicada
-- (sem ela, todo papel novo executa a RPC do Manager com user_id alheio).
--
-- O que entra, na ordem:
--   1. Papel de LOGIN `chat_readonly`, sem membership em papel nenhum, sem
--      BYPASSRLS, sem CREATE. Nao e membro de nada => set_config('role', ...)
--      e SET ROLE dao permission denied. Timeout/work_mem/read-only/search_path
--      no proprio papel. SEM SENHA neste arquivo: a senha entra fora do git
--      (psql "$DB_URL" -v pw="$CHAT_DB_PASSWORD" -c "alter role chat_readonly password :'pw'").
--   2. Schema `chat`: o unico que o papel enxerga (USAGE). Nada em public.
--   3. chat.query_scopes: o escopo de UMA mensagem (pares pack/owner, evento,
--      corte de MQL, cerca), gravado pelo backend via RPC, lido por chat.scope().
--      O papel nao le a tabela; so a funcao (SECURITY DEFINER) le a linha do
--      token que esta no GUC app.chat_scope_token. Token errado => 0 linhas.
--   4. Views: packs, ads, ad_daily, ad_daily_events — lentes sobre o rollup e
--      o inventario, com a MESMA aritmetica da RPC v145 (numeradores ponderados
--      *_wsum, resultados por posicao no array, leads/MQL do histograma) — o
--      diferencial (tests/148_diferencial.py) e o que prova isso.
--      Grao de ad_daily = pack x anuncio x dia, igual ao CTE `keys` da v145
--      (desde a 145 nao ha dedup: packs sobrepostos sao bloqueados na selecao).
--   5. RPCs public.chat_open_scope / chat_close_scope / chat_claim_lease /
--      chat_release_lease (so service_role — e
--      REVOGADAS de anon/authenticated, que em public herdam EXECUTE pelos
--      default privileges do Supabase) e chat.sweep_query_scopes no pg_cron.
--      chat_open_scope recebe (ator, packs, evento) e deriva TUDO no banco:
--      acesso e dono (resolve_pack_access), datas atuais dos packs, evento em
--      conversion_keys com a normalizacao da RPC, corte unico de MQL
--      (resolve_pack_mql_leadscore_min). O Python nao consegue cunhar token
--      para pack que o ator nao le: a fronteira de confianca e o banco.
--   6. Tabelas do produto: chat_conversations, chat_messages, chat_user_leases,
--      RLS por user_id como o resto do app.
--
-- Rollback: 148_rollback.sql (drop schema chat cascade, drop das 3 tabelas,
-- das 2 RPCs e do papel). Nada do app depende disto ate o passo 5 do plano.
-- ===========================================================================
BEGIN;

-- ---------------------------------------------------------------------------
-- 1. Papel
-- ---------------------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'chat_readonly') THEN
    CREATE ROLE chat_readonly LOGIN NOINHERIT NOBYPASSRLS NOCREATEDB NOCREATEROLE NOSUPERUSER
      CONNECTION LIMIT 8;
  END IF;
END $$;
ALTER ROLE chat_readonly SET statement_timeout = '10s';
ALTER ROLE chat_readonly SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE chat_readonly SET work_mem = '32MB';
ALTER ROLE chat_readonly SET default_transaction_read_only = on;
ALTER ROLE chat_readonly SET search_path = chat;
DO $$ BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO chat_readonly', current_database());
END $$;

-- ---------------------------------------------------------------------------
-- 2. Schema
-- ---------------------------------------------------------------------------
CREATE SCHEMA IF NOT EXISTS chat AUTHORIZATION postgres;
REVOKE ALL ON SCHEMA chat FROM PUBLIC;
GRANT USAGE ON SCHEMA chat TO chat_readonly;

-- ---------------------------------------------------------------------------
-- 3. Escopo por token
-- ---------------------------------------------------------------------------
CREATE TABLE chat.query_scopes (
  token        uuid PRIMARY KEY,
  pairs        jsonb NOT NULL,          -- [{"pack_id": uuid, "owner_id": uuid}, ...]
  conv_key_id  integer,                 -- evento do setup ja resolvido em conversion_keys; NULL = sem evento
  mql_cut      numeric,                 -- resolve_pack_mql_leadscore_min; NULL = MQL indisponivel
  fence_start  date NOT NULL,
  fence_stop   date NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL
);
CREATE INDEX query_scopes_expires_idx ON chat.query_scopes (expires_at);
REVOKE ALL ON chat.query_scopes FROM PUBLIC, chat_readonly;

-- A unica porta do papel para o escopo. Token invalido ou vencido => vazio.
CREATE FUNCTION chat.scope()
RETURNS TABLE (pack_id uuid, owner_id uuid, conv_key_id integer, mql_cut numeric, fence_start date, fence_stop date)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = ''
AS $$
  SELECT (p ->> 'pack_id')::uuid, (p ->> 'owner_id')::uuid,
         s.conv_key_id, s.mql_cut, s.fence_start, s.fence_stop
  FROM chat.query_scopes s
  CROSS JOIN LATERAL jsonb_array_elements(s.pairs) p
  WHERE s.token = CASE
                    WHEN coalesce(pg_catalog.current_setting('app.chat_scope_token', true), '')
                         ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                    THEN pg_catalog.current_setting('app.chat_scope_token', true)::uuid
                  END
    AND s.expires_at > pg_catalog.now();
$$;
-- SECURITY DEFINER + SET search_path nunca e inlinada: sem isto o planner assume
-- 1000 pares e prefere hash join sobre o rollup inteiro; sao 1-5 pares.
ALTER FUNCTION chat.scope() ROWS 5 COST 10;
REVOKE ALL ON FUNCTION chat.scope() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION chat.scope() TO chat_readonly;

-- url-encode minimo (RFC 3986 unreserved) para o deep link do Manager.
CREATE FUNCTION chat.urlencode(p text)
RETURNS text LANGUAGE sql IMMUTABLE STRICT
SET search_path = ''
AS $$
  SELECT pg_catalog.string_agg(
    CASE WHEN c ~ '^[A-Za-z0-9._~-]$' THEN c
         ELSE pg_catalog.regexp_replace(pg_catalog.encode(pg_catalog.convert_to(c, 'UTF8'), 'hex'), '(..)', '%\1', 'g')
    END, '' ORDER BY i)
  FROM pg_catalog.regexp_split_to_table(p, '') WITH ORDINALITY AS t(c, i);
$$;
REVOKE ALL ON FUNCTION chat.urlencode(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION chat.urlencode(text) TO chat_readonly;

-- ---------------------------------------------------------------------------
-- 4. Views (owner postgres => leem as tabelas base; o papel so le as views)
-- ---------------------------------------------------------------------------
CREATE VIEW chat.packs AS
SELECT
  p.id                       AS pack_id,
  p.name                     AS pack,
  p.date_start,
  p.date_stop,
  acc.currency               AS moeda,
  p.conversion_types         AS eventos,
  p.mql_leadscore_min,
  p.attribution_window_days  AS janela_atribuicao_dias,
  s.fence_start              AS historico_desde,
  s.fence_stop               AS historico_ate
FROM chat.scope() s
JOIN public.packs p ON p.id = s.pack_id AND p.user_id = s.owner_id
LEFT JOIN public.ad_accounts acc ON acc.user_id = p.user_id AND acc.id = p.adaccount_id;

CREATE VIEW chat.ad_daily AS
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
  -- por linha (lateral), como o leads_by_group da v145; corte unico do setup
  h.leads,
  h.leadscore_soma,
  CASE WHEN s.mql_cut IS NULL THEN NULL ELSE h.mql END               AS mql,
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
         coalesce(sum(q) FILTER (WHERE sc >= s.mql_cut), 0)::bigint    AS mql
  FROM unnest(d.lead_scores, d.lead_qtys) AS x(sc, q)
) h;

CREATE VIEW chat.ad_daily_events AS
SELECT
  s.pack_id,
  d.ad_id,
  coalesce(nullif(d.ad_name, ''), d.ad_id) AS anuncio,
  d.date       AS dia,
  ck.key       AS evento,
  pr.value     AS valor
FROM chat.scope() s
JOIN public.ad_performance_daily d
  ON d.user_id = s.owner_id AND d.pack_id = s.pack_id
 AND d.date >= s.fence_start AND d.date <= s.fence_stop
CROSS JOIN LATERAL unnest(d.conv_key_ids, d.conv_values) AS pr(key_id, value)
JOIN public.conversion_keys ck ON ck.id = pr.key_id;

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

REVOKE ALL ON ALL TABLES IN SCHEMA chat FROM PUBLIC;
GRANT SELECT ON chat.packs, chat.ads, chat.ad_daily, chat.ad_daily_events TO chat_readonly;

-- ---------------------------------------------------------------------------
-- 5. RPCs do backend (service_role) e varredura
-- ---------------------------------------------------------------------------
CREATE FUNCTION public.chat_open_scope(
  p_actor_id uuid, p_pack_ids uuid[], p_action_key text DEFAULT NULL, p_ttl_seconds integer DEFAULT 300)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  v_token uuid := pg_catalog.gen_random_uuid();
  v_key text := pg_catalog.btrim(coalesce(p_action_key, ''));
  v_key_id integer;
  v_mql numeric;
  v_packs jsonb;
  v_pairs jsonb;
  v_ids uuid[];
  v_missing jsonb;
  v_start date;
  v_stop date;
BEGIN
  IF p_actor_id IS NULL OR p_pack_ids IS NULL OR pg_catalog.cardinality(p_pack_ids) = 0 THEN
    RAISE EXCEPTION 'chat_open_scope: ator e packs sao obrigatorios' USING ERRCODE = '22023';
  END IF;

  -- Acesso e dono: proprio OU compartilhado. Pack inacessivel nao entra.
  -- Datas ATUAIS dos packs (auto_refresh avança date_stop). Ordem = a pedida.
  SELECT coalesce(jsonb_agg(jsonb_build_object(
           'pack_id', x.pack_id, 'owner_id', x.owner_id, 'role', x.role, 'name', x.name,
           'date_start', x.date_start, 'date_stop', x.date_stop) ORDER BY x.ord), '[]'::jsonb),
         coalesce(jsonb_agg(jsonb_build_object('pack_id', x.pack_id, 'owner_id', x.owner_id) ORDER BY x.ord), '[]'::jsonb),
         pg_catalog.array_agg(x.pack_id ORDER BY x.ord),
         min(least(x.date_start, x.date_stop)),
         max(greatest(x.date_start, x.date_stop))
    INTO v_packs, v_pairs, v_ids, v_start, v_stop
  FROM (
    SELECT DISTINCT ON (a.pack_id) a.pack_id, a.owner_id, a.role, p.name, p.date_start, p.date_stop, req.ord
    FROM pg_catalog.unnest(p_pack_ids) WITH ORDINALITY AS req(pack_id, ord)
    JOIN public.resolve_pack_access(p_pack_ids, p_actor_id) a ON a.pack_id = req.pack_id
    JOIN public.packs p ON p.id = a.pack_id AND p.user_id = a.owner_id
    ORDER BY a.pack_id, req.ord
  ) x;

  SELECT coalesce(jsonb_agg(req.pack_id ORDER BY req.ord), '[]'::jsonb) INTO v_missing
  FROM pg_catalog.unnest(p_pack_ids) WITH ORDINALITY AS req(pack_id, ord)
  WHERE NOT (req.pack_id = ANY (coalesce(v_ids, ARRAY[]::uuid[])));

  -- Evento: mesma normalizacao da RPC do Manager (sem prefixo => 'conversion:').
  -- Chave desconhecida => NULL => `resultados` 0, como na v145.
  IF v_key <> '' AND v_key NOT LIKE 'conversion:%' AND v_key NOT LIKE 'action:%' THEN
    v_key := 'conversion:' || v_key;
  END IF;
  IF v_key = '' THEN
    v_key := NULL;
  ELSE
    SELECT ck.id INTO v_key_id FROM public.conversion_keys ck WHERE ck.key = v_key;
  END IF;

  -- Corte unico de MQL para a selecao acessivel; NULL = indisponivel (nunca 0).
  IF v_ids IS NOT NULL THEN
    v_mql := public.resolve_pack_mql_leadscore_min(p_actor_id, v_ids);
    IF v_mql IS NOT NULL AND v_mql < 0 THEN v_mql := NULL; END IF;
  END IF;

  IF v_ids IS NOT NULL THEN
    INSERT INTO chat.query_scopes (token, pairs, conv_key_id, mql_cut, fence_start, fence_stop, expires_at)
    VALUES (v_token, v_pairs, v_key_id, v_mql, v_start, v_stop,
            pg_catalog.now() + make_interval(secs => greatest(30, least(coalesce(p_ttl_seconds, 300), 900))));
  ELSE
    v_token := NULL;   -- nada acessivel: nao ha escopo a abrir
  END IF;

  RETURN jsonb_build_object(
    'token', v_token,
    'packs', v_packs,
    'missing_pack_ids', v_missing,
    'action_key', v_key,
    'conv_key_id', v_key_id,
    'mql_cut', v_mql,
    'fence_start', v_start,
    'fence_stop', v_stop
  );
END $$;
-- Em public, os default privileges do Supabase dao EXECUTE a anon/authenticated:
-- revogar de PUBLIC nao basta (revisao de codigo do passo 3).
REVOKE ALL ON FUNCTION public.chat_open_scope(uuid, uuid[], text, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.chat_open_scope(uuid, uuid[], text, integer) TO service_role;

CREATE FUNCTION public.chat_close_scope(p_token uuid)
RETURNS void LANGUAGE sql SECURITY DEFINER
SET search_path = ''
AS $$ DELETE FROM chat.query_scopes WHERE token = p_token; $$;
REVOKE ALL ON FUNCTION public.chat_close_scope(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.chat_close_scope(uuid) TO service_role;

CREATE FUNCTION chat.sweep_query_scopes()
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE v_n integer;
BEGIN
  DELETE FROM chat.query_scopes WHERE expires_at < pg_catalog.now();
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n;
END $$;
REVOKE ALL ON FUNCTION chat.sweep_query_scopes() FROM PUBLIC;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'cron') THEN
    PERFORM cron.schedule('chat_sweep_query_scopes', '*/10 * * * *', 'select chat.sweep_query_scopes()');
  END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 6. Tabelas do produto (public, RLS por user_id como o resto)
-- ---------------------------------------------------------------------------
CREATE TABLE public.chat_conversations (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  title               text,
  pack_ids            uuid[] NOT NULL,
  action_type         text,
  focus_date_start    date NOT NULL,
  focus_date_stop     date NOT NULL,
  status              text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'pack_unavailable')),
  cancel_requested_at timestamptz,
  archived_at         timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX chat_conversations_user_updated_idx ON public.chat_conversations (user_id, updated_at DESC);
CREATE TRIGGER chat_conversations_set_updated_at BEFORE UPDATE ON public.chat_conversations
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE TABLE public.chat_messages (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id uuid NOT NULL REFERENCES public.chat_conversations(id) ON DELETE CASCADE,
  user_id         uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  role            text NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
  content         text,
  status          text NOT NULL DEFAULT 'complete'
                  CHECK (status IN ('pending', 'complete', 'partial', 'failed', 'cancelled')),
  failure_reason  text,
  progress        jsonb NOT NULL DEFAULT '[]'::jsonb,
  tool_calls      jsonb NOT NULL DEFAULT '[]'::jsonb,
  usage           jsonb,
  action_type     text,
  created_at      timestamptz NOT NULL DEFAULT now(),
  completed_at    timestamptz
);
CREATE INDEX chat_messages_conversation_idx ON public.chat_messages (conversation_id, created_at);
-- cota diaria: sum por usuario no dia
CREATE INDEX chat_messages_user_created_idx ON public.chat_messages (user_id, created_at DESC);

CREATE TABLE public.chat_user_leases (
  user_id     uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  busy_until  timestamptz NOT NULL,
  message_id  uuid
);

ALTER TABLE public.chat_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.chat_messages      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.chat_user_leases   ENABLE ROW LEVEL SECURITY;
-- Leitura pelo proprio usuario (JWT); toda escrita e do backend (service_role, BYPASSRLS).
CREATE POLICY chat_conversations_select_own ON public.chat_conversations
  FOR SELECT TO authenticated USING (user_id = (SELECT auth.uid()));
CREATE POLICY chat_messages_select_own ON public.chat_messages
  FOR SELECT TO authenticated USING (user_id = (SELECT auth.uid()));
CREATE POLICY chat_user_leases_select_own ON public.chat_user_leases
  FOR SELECT TO authenticated USING (user_id = (SELECT auth.uid()));

-- O papel do sandbox NAO enxerga nada disto (nem tem USAGE em public para tentar).
REVOKE ALL ON public.chat_conversations, public.chat_messages, public.chat_user_leases FROM chat_readonly;
-- Escrita e do backend (service_role). Os default privileges do Supabase dao ALL
-- a anon/authenticated em tabela nova; a RLS sem policy de escrita ja nega, e o
-- REVOKE deixa isso explicito no nivel da tabela (teste: tests/150_rls.test.sql).
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
  ON public.chat_conversations, public.chat_messages, public.chat_user_leases FROM anon, authenticated;
REVOKE ALL ON public.chat_conversations, public.chat_messages, public.chat_user_leases FROM anon;
-- Explicito (nao depender dos default privileges de quem roda a migration: em
-- producao e `postgres`, no lab e outro papel): o usuario le o que e dele pela
-- RLS; o backend (service_role, BYPASSRLS) escreve.
GRANT SELECT ON public.chat_conversations, public.chat_messages, public.chat_user_leases TO authenticated;
GRANT ALL ON public.chat_conversations, public.chat_messages, public.chat_user_leases TO service_role;

-- Lease por usuario (dec. 21 revisada): UMA mensagem em execucao por usuario,
-- em qualquer conversa; claim atomico (ON CONFLICT trava a linha: duas abas ao
-- mesmo tempo => a segunda ve o busy_until novo e perde), expiracao fixa, SEM
-- renovacao. Release so pelo detentor (message_id): um loop morto de mensagem
-- anterior nao solta o lease da atual.
CREATE FUNCTION public.chat_claim_lease(p_user_id uuid, p_message_id uuid, p_seconds integer DEFAULT 180)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  v_secs integer := greatest(10, least(coalesce(p_seconds, 180), 900));
  v_row public.chat_user_leases%ROWTYPE;
BEGIN
  IF p_user_id IS NULL OR p_message_id IS NULL THEN
    RAISE EXCEPTION 'chat_claim_lease: usuario e mensagem sao obrigatorios' USING ERRCODE = '22023';
  END IF;
  INSERT INTO public.chat_user_leases (user_id, busy_until, message_id)
  VALUES (p_user_id, pg_catalog.now() + make_interval(secs => v_secs), p_message_id)
  ON CONFLICT (user_id) DO UPDATE
    SET busy_until = EXCLUDED.busy_until, message_id = EXCLUDED.message_id
    WHERE public.chat_user_leases.busy_until <= pg_catalog.now()
  RETURNING * INTO v_row;
  IF v_row.user_id IS NULL THEN
    SELECT * INTO v_row FROM public.chat_user_leases WHERE user_id = p_user_id;
    RETURN jsonb_build_object('claimed', false, 'message_id', v_row.message_id, 'busy_until', v_row.busy_until);
  END IF;
  RETURN jsonb_build_object('claimed', true, 'message_id', v_row.message_id, 'busy_until', v_row.busy_until);
END $$;
REVOKE ALL ON FUNCTION public.chat_claim_lease(uuid, uuid, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.chat_claim_lease(uuid, uuid, integer) TO service_role;

CREATE FUNCTION public.chat_release_lease(p_user_id uuid, p_message_id uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE v_n integer;
BEGIN
  DELETE FROM public.chat_user_leases WHERE user_id = p_user_id AND message_id = p_message_id;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  RETURN v_n > 0;
END $$;
REVOKE ALL ON FUNCTION public.chat_release_lease(uuid, uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.chat_release_lease(uuid, uuid) TO service_role;

-- ---------------------------------------------------------------------------
-- Provas antes de commitar
-- ---------------------------------------------------------------------------
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_auth_members WHERE member = 'chat_readonly'::regrole) THEN
    RAISE EXCEPTION '150 abortada: chat_readonly e membro de outro papel';
  END IF;
  IF EXISTS (
    SELECT 1 FROM unnest(ARRAY['public', 'anon', 'authenticated']) r
    WHERE has_function_privilege(r, 'chat.scope()', 'execute')
       OR has_function_privilege(r, 'chat.urlencode(text)', 'execute')
       OR has_function_privilege(r, 'public.chat_open_scope(uuid,uuid[],text,integer)', 'execute')
       OR has_function_privilege(r, 'public.chat_close_scope(uuid)', 'execute')
       OR has_function_privilege(r, 'public.chat_claim_lease(uuid,uuid,integer)', 'execute')
       OR has_function_privilege(r, 'public.chat_release_lease(uuid,uuid)', 'execute')
  ) THEN
    RAISE EXCEPTION '150 abortada: funcao do chat executavel por public/anon/authenticated';
  END IF;
  -- Inventario POSITIVO do papel nos schemas que controlamos: exatamente as 4
  -- views e as 2 funcoes. Qualquer coisa a mais em public/chat (uma funcao
  -- ainda aberta a PUBLIC porque a 149 nao foi aplicada, um grant esquecido)
  -- aborta aqui — e o teste 150_sandbox repete a checagem como o proprio papel.
  IF (SELECT string_agg(n.nspname || '.' || c.relname, ',' ORDER BY n.nspname || '.' || c.relname)
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname IN ('public', 'chat') AND c.relkind IN ('r', 'v', 'm', 'p', 'f')
        AND has_table_privilege('chat_readonly', c.oid, 'select'))
     IS DISTINCT FROM 'chat.ad_daily,chat.ad_daily_events,chat.ads,chat.packs' THEN
    RAISE EXCEPTION '150 abortada: chat_readonly le relacao alem das 4 views: %',
      (SELECT string_agg(n.nspname || '.' || c.relname, ',' ORDER BY n.nspname || '.' || c.relname)
       FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
       WHERE n.nspname IN ('public', 'chat') AND c.relkind IN ('r', 'v', 'm', 'p', 'f')
         AND has_table_privilege('chat_readonly', c.oid, 'select'));
  END IF;
  IF (SELECT string_agg(n.nspname || '.' || p.proname, ',' ORDER BY n.nspname || '.' || p.proname)
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
      WHERE n.nspname IN ('public', 'chat')
        AND has_function_privilege('chat_readonly', p.oid, 'execute'))
     IS DISTINCT FROM 'chat.scope,chat.urlencode' THEN
    RAISE EXCEPTION '150 abortada: chat_readonly executa funcao alem de scope/urlencode (149 aplicada?): %',
      (SELECT string_agg(n.nspname || '.' || p.proname, ',' ORDER BY n.nspname || '.' || p.proname)
       FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
       WHERE n.nspname IN ('public', 'chat')
         AND has_function_privilege('chat_readonly', p.oid, 'execute'));
  END IF;
  IF has_table_privilege('chat_readonly', 'chat.query_scopes', 'select')
     OR has_table_privilege('chat_readonly', 'public.ad_performance_daily', 'select')
     OR has_table_privilege('chat_readonly', 'public.chat_messages', 'select') THEN
    RAISE EXCEPTION '150 abortada: chat_readonly le tabela que nao devia';
  END IF;
  IF NOT has_table_privilege('chat_readonly', 'chat.ad_daily', 'select') THEN
    RAISE EXCEPTION '150 abortada: chat_readonly nao le chat.ad_daily';
  END IF;
END $$;

COMMIT;
