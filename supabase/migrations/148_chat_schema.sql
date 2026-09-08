-- ===========================================================================
-- 148. Schema `chat`: o sandbox de SQL do Chat Analista.
--
-- Spec: documentation/chat-analista-design.md (6.2, 6.5) e o passo 2 de
-- documentation/chat-analista-implementacao.md. Pre-requisito: 147 aplicada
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
--   5. RPCs public.chat_open_scope / chat_close_scope (so service_role) e
--      chat.sweep_query_scopes no pg_cron (escopos orfaos de crash/deploy).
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
  d.ad_name                                AS anuncio,
  d.date                                   AS dia,
  d.spend,
  d.impressions,
  d.clicks,
  d.inline_link_clicks,
  d.lpv,
  d.plays,
  d.thruplays,
  d.reach,
  -- numeradores ponderados: toda razao do dicionario e sum(x_wsum)/sum(base),
  -- exatamente como per_ad/grp na v145
  (d.hook_value * d.plays)::numeric              AS hook_wsum,
  (d.hold_rate * d.plays)::numeric               AS hold_wsum,
  (d.video_watched_p50 * d.plays)::numeric       AS p50_wsum,
  (d.video_watched_p75 * d.plays)::numeric       AS p75_wsum,
  (d.scroll_stop_value * d.plays)::numeric       AS scroll_stop_wsum,
  (d.frequency * d.impressions)::numeric         AS freq_wsum,
  -- leads/MQL do histograma (lead_scores x lead_qtys), corte unico do setup
  CASE WHEN cardinality(d.lead_qtys) > 0
       THEN (SELECT sum(q) FROM unnest(d.lead_qtys) q) ELSE 0 END::bigint        AS leads,
  CASE WHEN cardinality(d.lead_qtys) > 0
       THEN (SELECT sum(sc * q) FROM unnest(d.lead_scores, d.lead_qtys) x(sc, q)) ELSE 0 END::numeric AS leadscore_soma,
  CASE WHEN s.mql_cut IS NULL THEN NULL
       WHEN cardinality(d.lead_qtys) > 0
       THEN (SELECT coalesce(sum(q), 0) FROM unnest(d.lead_scores, d.lead_qtys) x(sc, q) WHERE sc >= s.mql_cut)
       ELSE 0 END::bigint                                                         AS mql,
  -- evento do setup por posicao no array (identico a `results` na v145)
  coalesce(d.conv_values[array_position(d.conv_key_ids, s.conv_key_id)], 0)::numeric AS resultados
FROM chat.scope() s
JOIN public.ad_performance_daily d
  ON d.user_id = s.owner_id AND d.pack_id = s.pack_id
 AND d.date >= s.fence_start AND d.date <= s.fence_stop
JOIN public.packs p ON p.id = s.pack_id
LEFT JOIN public.ad_accounts acc ON acc.user_id = s.owner_id AND acc.id = d.account_id;

CREATE VIEW chat.ad_daily_events AS
SELECT
  s.pack_id,
  d.ad_id,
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
  a.ad_name            AS anuncio,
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
  '/manager?drill=a:' || chat.urlencode(coalesce(nullif(a.ad_name, ''), a.ad_id)) AS url_hookify
FROM public.ads a
JOIN LATERAL (
  SELECT array_agg(DISTINCT s.owner_id) AS owners
  FROM chat.scope() s
  WHERE s.owner_id = a.user_id AND a.pack_ids @> ARRAY[s.pack_id]
) sc ON sc.owners IS NOT NULL
LEFT JOIN public.ad_accounts acc ON acc.user_id = a.user_id AND acc.id = a.account_id
-- tipo de midia e transcricao por NOME, entre os donos do escopo, como na v145
LEFT JOIN LATERAL (
  SELECT CASE max(CASE x.media_type WHEN 'video' THEN 2 WHEN 'image' THEN 1 END)
           WHEN 2 THEN 'video' WHEN 1 THEN 'image' END AS tipo_midia
  FROM public.ads x
  WHERE x.user_id = ANY (SELECT owner_id FROM chat.scope())
    AND x.ad_name = coalesce(nullif(a.ad_name, ''), a.ad_id)
) mt ON true
LEFT JOIN LATERAL (
  SELECT bool_or(t.status = 'completed') AS tem_transcricao
  FROM public.ad_transcriptions t
  WHERE t.user_id = ANY (SELECT owner_id FROM chat.scope())
    AND t.ad_name = coalesce(nullif(a.ad_name, ''), a.ad_id)
) tr ON true;

REVOKE ALL ON ALL TABLES IN SCHEMA chat FROM PUBLIC;
GRANT SELECT ON chat.packs, chat.ads, chat.ad_daily, chat.ad_daily_events TO chat_readonly;

-- ---------------------------------------------------------------------------
-- 5. RPCs do backend (service_role) e varredura
-- ---------------------------------------------------------------------------
CREATE FUNCTION public.chat_open_scope(
  p_pairs jsonb, p_conv_key_id integer, p_mql_cut numeric,
  p_fence_start date, p_fence_stop date, p_ttl_seconds integer DEFAULT 300)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE v_token uuid := pg_catalog.gen_random_uuid();
BEGIN
  IF pg_catalog.jsonb_typeof(p_pairs) <> 'array' OR pg_catalog.jsonb_array_length(p_pairs) = 0 THEN
    RAISE EXCEPTION 'chat_open_scope: p_pairs precisa ser um array nao vazio' USING ERRCODE = '22023';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements(p_pairs) e
             WHERE (e ->> 'pack_id') IS NULL OR (e ->> 'owner_id') IS NULL) THEN
    RAISE EXCEPTION 'chat_open_scope: cada par precisa de pack_id e owner_id' USING ERRCODE = '22023';
  END IF;
  INSERT INTO chat.query_scopes (token, pairs, conv_key_id, mql_cut, fence_start, fence_stop, expires_at)
  VALUES (v_token, p_pairs, p_conv_key_id, p_mql_cut,
          least(p_fence_start, p_fence_stop), greatest(p_fence_start, p_fence_stop),
          pg_catalog.now() + make_interval(secs => greatest(30, least(coalesce(p_ttl_seconds, 300), 900))));
  RETURN v_token;
END $$;
REVOKE ALL ON FUNCTION public.chat_open_scope(jsonb, integer, numeric, date, date, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.chat_open_scope(jsonb, integer, numeric, date, date, integer) TO service_role;

CREATE FUNCTION public.chat_close_scope(p_token uuid)
RETURNS void LANGUAGE sql SECURITY DEFINER
SET search_path = ''
AS $$ DELETE FROM chat.query_scopes WHERE token = p_token; $$;
REVOKE ALL ON FUNCTION public.chat_close_scope(uuid) FROM PUBLIC;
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

-- ---------------------------------------------------------------------------
-- Provas antes de commitar
-- ---------------------------------------------------------------------------
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_auth_members WHERE member = 'chat_readonly'::regrole) THEN
    RAISE EXCEPTION '148 abortada: chat_readonly e membro de outro papel';
  END IF;
  IF has_function_privilege('public', 'chat.scope()', 'execute')
     OR has_function_privilege('public', 'public.chat_open_scope(jsonb,integer,numeric,date,date,integer)', 'execute')
     OR has_function_privilege('public', 'public.chat_close_scope(uuid)', 'execute') THEN
    RAISE EXCEPTION '148 abortada: funcao do chat executavel por PUBLIC';
  END IF;
  IF has_table_privilege('chat_readonly', 'chat.query_scopes', 'select')
     OR has_table_privilege('chat_readonly', 'public.ad_performance_daily', 'select')
     OR has_table_privilege('chat_readonly', 'public.chat_messages', 'select') THEN
    RAISE EXCEPTION '148 abortada: chat_readonly le tabela que nao devia';
  END IF;
  IF NOT has_table_privilege('chat_readonly', 'chat.ad_daily', 'select') THEN
    RAISE EXCEPTION '148 abortada: chat_readonly nao le chat.ad_daily';
  END IF;
END $$;

COMMIT;
