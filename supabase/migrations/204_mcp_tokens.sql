-- 204: MCP do Hookify — token pessoal e registro de chamadas.
--
-- O cliente gera um token nas Configurações e cola no conector do Claude/Cursor. Guardamos
-- só o sha256 (quem lê o banco não consegue usar o token); o texto aparece UMA vez, na
-- criação. `prefix` (os primeiros caracteres) serve para a pessoa reconhecer qual é qual.
--
-- `mcp_calls` é a cota diária (300 chamadas por usuário, contadas pelo backend) e a
-- telemetria (qual ferramenta, quanto tempo, se deu certo).
--
-- Só o backend (service_role) lê e escreve as duas: nem o próprio usuário lê o hash.

CREATE TABLE public.mcp_tokens (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  name         text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60),
  token_hash   text NOT NULL UNIQUE,
  prefix       text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_used_at timestamptz,
  revoked_at   timestamptz
);
CREATE INDEX mcp_tokens_user_idx ON public.mcp_tokens (user_id, created_at DESC);

CREATE TABLE public.mcp_calls (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id     uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  token_id    uuid REFERENCES public.mcp_tokens(id) ON DELETE SET NULL,
  tool        text NOT NULL,
  ok          boolean NOT NULL,
  duration_ms integer,
  created_at  timestamptz NOT NULL DEFAULT now()
);
-- cota diária: count por usuário desde a meia-noite
CREATE INDEX mcp_calls_user_created_idx ON public.mcp_calls (user_id, created_at DESC);

ALTER TABLE public.mcp_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.mcp_calls  ENABLE ROW LEVEL SECURITY;
-- Sem policy: anon/authenticated não leem nem escrevem. Os default privileges do Supabase
-- dão ALL a anon/authenticated em tabela nova; o REVOKE deixa a negação explícita.
REVOKE ALL ON public.mcp_tokens, public.mcp_calls FROM anon, authenticated;
REVOKE ALL ON public.mcp_tokens, public.mcp_calls FROM chat_readonly;
GRANT ALL ON public.mcp_tokens, public.mcp_calls TO service_role;
