# Chat Analista — plano de implementação

Companheiro de `chat-analista-design.md` (o *o quê* e o *por quê*). Este arquivo é o
*como* e *em que ordem*: cada passo tem entregável, arquivos, e o **teste que o libera**
— nada avança sem o critério do passo anterior verde. Branch: `feat/chat-analista`.

Convenções: "lab" = `hookify_lab` (memória `db_connection`), restaurado do dump atual
antes de cada passo de banco, `jit=off`, VACUUM antes de medir (lições da 145).
Todo teste novo é **sabotado de propósito** uma vez antes de contar como prova.

---

## Passo 0 — Medir antes de assumir (½ dia)

Quatro números do design (§6.8) ainda são hipótese. Sem eles os tetos são chute.

| Medida | Como | Vai para |
|---|---|---|
| Conexões em pico | `select count(*), state from pg_stat_activity group by 2` em horário de refresh; 3 amostras | §6.8 "pool" |
| `default_pool_size` do Supavisor e tier de compute | dashboard do Supabase | §6.8 |
| Supavisor autentica papel custom? | criar `probe_role` com senha no lab remoto **não** — testar em prod só no passo 2; aqui: ler a doc do Supavisor + confirmar formato `chat_readonly.<ref>` | passo 2 |
| Modelo e preço | `CHAT_MODEL` decidido; preço de tabela da Anthropic anotado | §6.8 |

**Medido em 2026-09-08 11:39 BRT (fora do pico)**: 19/60 conexões (6 PostgREST ociosas,
~8 internas do Supabase, 1 pooler); `authenticator` com `statement_timeout = 8s`;
12 SECURITY DEFINER abertas a PUBLIC confirmadas ao vivo. Falta: 2 amostras no pico de
refresh, `default_pool_size` (dashboard), modelo/preço.

**Critério de pronto**: §6.8 do design atualizado com números medidos, sem "a confirmar".

---

## Passo 1 — Migration 149: fechar `public` a PUBLIC (1 dia, vale por si)

**Entregável**: `supabase/migrations/147_revoke_public.sql`
```sql
revoke usage on schema public from public;
revoke execute on all functions in schema public from public;
alter default privileges for role postgres in schema public revoke execute on functions from public;
-- (repetir para supabase_admin se for owner de alguma função)
```
Os grants explícitos a `anon`/`authenticated`/`service_role` já existem no dump (via
`ALTER DEFAULT PRIVILEGES`); a migration **verifica** isso antes de revogar: para cada
uma das 12 funções SECURITY DEFINER abertas, `has_function_privilege('authenticated', f,
'execute')` e `('service_role', …)` = true, senão aborta.

**Testes que liberam** (no lab, do dump atual):
1. Suíte existente de SQL (`supabase/tests/*.sql`, `*.py`) verde como `authenticated`
   e como `service_role`.
2. Smoke das RPCs que o app chama: `fetch_manager_performance_base_v145`,
   `fetch_entity_performance_v145`, `resolve_pack_access`, `detect_pack_conflicts`,
   `claim_job_processing` — como `authenticated` (com JWT falso via `set_config
   request.jwt.claims`) e como `service_role`.
3. Sabotagem: `create role probe login; set role probe; select
   public.fetch_manager_performance_base_v145('<uuid alheio>', …)` → **permission
   denied**; `select * from public.ads` → permission denied.
4. Backend contra o lab: `pytest backend/tests` com `SUPABASE_URL` apontando pro lab
   (se o lab tiver PostgREST) — senão, checklist manual das telas: Manager, Packs,
   Insights, Plano, refresh de pack, planilha, compartilhamento.

**Deploy**: fora de horário; rollback = `grant usage on schema public to public` +
`grant execute on all functions in schema public to public` (arquivo
`147_rollback.sql` pronto antes de aplicar). Depois: regenerar `schema.sql` +
`schema_map.md`, commit "chore(schema)".

**Critério de pronto**: 1–3 verdes no lab; app funcionando em produção 24 h depois do
deploy sem erro 42501 no Sentry.

**Estado em 2026-09-08 — lab verde, produção pendente.**
- Lab refeito do dump de produção do dia **com owners e ACLs** (o roteiro do
  `tests/README.md` usava `--no-owner --no-acl`, o que tornaria qualquer teste de
  privilégio inútil). Paridade provada: 148 pares (função × papel) de
  `has_function_privilege` idênticos a produção; contagens, constraints, índices,
  triggers e policies iguais.
- Migration `147_execute_de_funcoes_deixa_de_ser_public.sql` + `147_rollback.sql` +
  `tests/147_execute_nao_e_public.test.sql` (14 asserções). Sequência executada:
  sabotagem antes (falha em A0) → aplicar (COMMIT, 6 pares perdidos, todos os
  esperados) → teste OK → rollback (estado volta a ser idêntico a produção, 148 pares)
  → teste falha de novo → reaplicar OK → aplicar por cima: idempotente.
- Regressão: 128 (32), 140 (17), 144 (12), 146 (5) OK. **134 e 142 já estavam quebrados antes da 149**:
  chamam `fetch_entity_performance_v133` e `fetch_manager_performance_base_v140`,
  apagadas pela 145 — dívida de teste, não regressão (registrar, arrumar à parte).
- O que o lab ensinou e mudou a migration: (1) `ALTER DEFAULT PRIVILEGES … IN SCHEMA`
  não subtrai — só o revoke **global** tira o PUBLIC das funções novas; (2) o
  `Forbidden` das RPCs usa errcode 42501, então o teste usa `has_function_privilege`
  e uma função que não se auto-verifica; (3) o rollback precisa devolver PUBLIC a
  **21** rotinas (12 SECURITY DEFINER + 9 auxiliares), não a todas; (4) 6 pares
  (papel, função) só existiam via PUBLIC — `anon` nas rankings series/retention e em
  2 triggers, `anon`/`authenticated` em `purge_pack_action_log` — nenhum em uso
  (backend chama com JWT ou service_role; frontend não usa `.rpc()`); a migration
  aceita exatamente esses e aborta em qualquer outro.
- USAGE no schema `public` **fica** com PUBLIC (11 papéis internos do Supabase
  dependem dele; sem grant em objeto, só expõe nomes).
- Próximo: aplicar em produção fora de horário (`psql "$DB_URL" -f …149…`), com
  `147_rollback.sql` à mão; depois `chore(schema)` regenerando `schema.sql`.

---

## Passo 2 — Migration 150: schema `chat` (2–3 dias, a peça de risco)

**Entregável**: `supabase/migrations/148_chat_schema.sql`, na ordem:
1. Papel `chat_readonly` LOGIN **sem senha** (bloco `DO … IF NOT EXISTS`), `NOBYPASSRLS
   NOCREATEDB NOCREATEROLE NOINHERIT`, `ALTER ROLE … SET statement_timeout='10s',
   work_mem='32MB', default_transaction_read_only=on, search_path=chat`.
2. Schema `chat`; `grant usage on schema chat to chat_readonly`.
3. `chat.query_scopes(token uuid pk, pairs jsonb, conv_key_id int, mql_cut numeric,
   fence_start date, fence_stop date, expires_at timestamptz)` — sem grant a
   `chat_readonly`.
4. `chat.scope()` SECURITY DEFINER STABLE `set search_path = ''`: lê a linha do token
   em `current_setting('app.chat_scope_token', true)` não vencida; `revoke from
   public; grant execute to chat_readonly`.
5. Views `chat.packs`, `chat.ads`, `chat.ad_daily`, `chat.ad_daily_events` (owner
   `postgres`, **sem** `security_invoker`), `grant select … to chat_readonly`.
   `ad_daily` lê `ad_performance_daily.pack_id` direto; dedup cross-silo igual ao CTE
   `keys` da v145; numeradores `*_wsum`; `mql` NULL quando `mql_cut` é NULL;
   `resultados` pelo `conv_key_id`.
6. RPCs `public.chat_open_scope(pairs, conv_key_id, mql_cut, fence) → token` e
   `public.chat_close_scope(token)`, SECURITY DEFINER, `revoke from public; grant to
   service_role`.
7. `chat.sweep_query_scopes()` + `cron.schedule` a cada 10 min (guardado por `IF
   EXISTS`), molde de `sweep_stale_pack_refresh`.
8. Tabelas `public.chat_conversations`, `public.chat_messages` (com `user_id`),
   `public.chat_user_leases` — RLS por `user_id` para `authenticated`; service role
   escreve.
9. Senha: **fora do arquivo** — `psql "$DB_URL" -v pw="$CHAT_DB_PASSWORD" -c "alter
   role chat_readonly password :'pw'"`; instrução no cabeçalho da migration e em
   `deploy/ENV_TEMPLATE.md`.

**Testes que liberam** (lab; os de sabotagem rodam **conectados como `chat_readonly`**):
- `supabase/tests/148_sandbox.test.sql` — a lista completa de §6.7 do design:
  `public.ad_metrics` → 42501; `public.fetch_manager_performance_base_v145(...)` →
  42501; `; drop` → 42601; `with d as (delete …)` na subquery → erro;
  `set_config('role','service_role')` → 42501; token trocado → 0 linhas;
  `set_config('statement_timeout','0',true)` + `pg_sleep(20)` → 57014 em 10 s;
  `set_config('work_mem','1GB',true)` + sort grande → 57014 sem derrubar; 501 linhas →
  `truncado`; `chat.query_scopes` → 42501; `pg_stat_activity` de outro `usename` →
  vazio; `pg_auth_members` do papel → 0 linhas; token vencido → 0 linhas.
- `supabase/tests/148_diferencial.py` — para 3 packs reais do dump (um compartilhado):
  por anúncio e total, **todas** as métricas do dicionário via `chat.ad_daily` ×
  `fetch_manager_performance_base_v145` (JSON idêntico, tolerância 1e-9 em razões);
  MQL = histograma da RPC + mesmo corte; pack sem corte → `mql` NULL. Harness no molde
  de `lab_145_antes/depois.sql`.
- Gate de performance: `select ad_id, sum(spend) … group by 1` sobre 3 packs × 90 dias
  em `< 2 s` frio e quente (`explain (analyze, buffers)` gravado no PR).

**Critério de pronto**: os três verdes no lab; aplicada em prod com a senha setada;
conexão de teste via pooler como `chat_readonly.<ref>` devolve `select 1`; `schema.sql`
regenerado.

**Estado em 2026-09-08 — lab verde, produção pendente (depende da 149 em produção).**
- `148_chat_schema.sql` + `148_rollback.sql` aplicados/desfeitos/reaplicados no lab
  (rollback provado: o diferencial volta a passar depois de rollback + reaplicação).
- **Sandbox** (`tests/148_sandbox.test.sql`, rodado **como `chat_readonly`**): 25
  checagens — escopo e wrapper funcionam; `public.*`, RPCs, `chat.query_scopes` e as
  tabelas do chat → 42501; `set_config('role', …)` → 42501; token aleatório/lixo/vazio
  → 0 linhas; `;`, comentário aberto, DML em CTE, UPDATE/INSERT → erro; `pg_sleep(20)`
  → 57014 em 10,0 s; `set_config('statement_timeout','0')` no mesmo statement → ainda
  10,0 s; `work_mem = 1GB` + sort de 300 M linhas → 57014 em 10,3 s; `limit 501`;
  `pg_stat_activity` de terceiros oculto; sem membership, sem atributos, read-only.
  Sabotado 3×: rodar como superusuário → falha em S1; `grant select on ad_metrics` →
  S1; `grant service_role to chat_readonly` → S5.
- **Diferencial** (`tests/148_diferencial.py`, views como `chat_readonly` × RPC v145
  como o ator): pack próprio maior (5.747 anúncios, 77 k linhas) e pack compartilhado
  lido pelo convidado viewer (4.997 anúncios): **0 divergências** em 23 métricas por
  anúncio (contagens, ponderadas, razões, resultados do evento, leads, leadscore
  médio, MQL pelo mesmo corte), totais, e tipo de mídia/transcrição por nome (275
  nomes). Sabotado: `chat.scope()` devolvendo `conv_key_id+1`/`mql_cut+10` → 1.454
  divergências.
- **Gate de performance**: soma por anúncio (spend, resultados, mql, leads, hook) sobre
  a cerca inteira do pack maior (77 k linhas, 5.747 anúncios): **65 ms frio / 46 ms
  quente** — o teto era 2 s.
- O que o lab corrigiu no design: (1) desde a 145 a RPC **não deduplica** (cada pack
  tem a sua linha; sobreposição é bloqueada na seleção) — a view segue o mesmo grão
  pack × anúncio × dia, e o "dedup como sentinela" saiu do doc; (2) cancelamento por
  `statement_timeout` (57014) **não é capturável dentro de um `DO`** — as checagens de
  tempo do teste rodam como statements de topo com `LAST_ERROR_SQLSTATE`; (3) o
  `round()` do Postgres arredonda meio para cima e o do Python é bancário — p50/p75
  no dicionário são `round()` em SQL; (4) a senha do papel no lab é `lab_chat`
  (só lab; em produção entra via `psql -v pw=…`).
- Próximo: 149 e 150 em produção (nessa ordem, fora de horário), senha do papel,
  `select 1` via pooler como `chat_readonly.<ref>`, `chore(schema)`.

---

## Passo 3 — Backend: fundação (1–2 dias)

**Entregável** (`backend/app/services/chat/`):
- `sandbox.py`: pool `asyncpg` (`CHAT_DATABASE_URL`, `min_size=0, max_size=1,
  statement_cache_size=0`), `run_query(sql, token) → {rows, truncated, ms} | {error}`
  com o wrapper exato de §6.2 (BEGIN read only → SET LOCAL statement_timeout →
  set_config → subquery) e `timeout=12`.
- `scope.py`: abre/fecha escopo via `chat_open_scope`/`chat_close_scope` (PostgREST,
  `asyncio.to_thread`), resolve `conv_key_id` com a normalização da RPC
  (`conversion:` + `conversion_keys`), `mql_cut` via `resolve_pack_mql_leadscore_min`,
  cerca das datas atuais dos packs, `resolve_pack_access`.
- `metrics_dictionary.md` + `prompt.py` (ordem: tools → regras → dicionário → setup +
  data de hoje por último).
- `requirements.txt`: `anthropic`, `asyncpg` pinados.

**Testes que liberam**:
- `backend/tests/test_chat_sandbox.py` (marker `lab`, pula sem `CHAT_DATABASE_URL`):
  wrapper produz o SQL esperado (unit), e contra o lab: `select 1` ok, 501 → truncated,
  erro do Postgres volta como `{error}` legível, timeout → `{error: 'timeout'}`.
- `test_chat_scope.py`: mock do PostgREST — evento `Purchase` → `conversion:Purchase` →
  id; pack revogado some dos pares; cerca = min/max das datas atuais.
- `test_chat_dictionary.py`: chaves do `.md` = `MetricKey` de `definitions.ts` menos
  `score` (parser por regex do `.ts`).

**Estado em 2026-09-09 — feito.**
- `services/chat/sandbox.py`: pool `asyncpg` (1/worker, `min_size=0`,
  `statement_cache_size=0`, criado na 1ª consulta, fechado no shutdown do app),
  `build_wrapper` (subquery + `limit 501`, `;` final removido, quebra de linha antes do
  fechamento contra `--`), `run_query` que nunca levanta (erro do Postgres volta legível
  com sqlstate; 57014 vira mensagem de "filtre mais"), `cap_rows` (500 linhas / 40 KB).
- `services/chat/scope.py`: `resolve_scope` (acesso e dono por `resolve_pack_access`;
  pack inacessível → `missing_pack_ids`; evento normalizado e resolvido em
  `conversion_keys`; corte único de MQL; cerca das datas atuais), `open_scope`/`close_scope`
  pelas RPCs da 150.
- `services/chat/metrics_dictionary.md` (26 métricas, 4 views, 8 regras, 3 exemplos) +
  `prompt.py` (regras → dicionário com `cache_control` → setup por último; sem
  "foco/cerca" no texto; ~10,9 k chars estáticos).
- `config.py`: todos os `CHAT_*` de §6.8 num bloco só; `ENV_TEMPLATE.md` atualizado.
- Testes: 33 unitários sem banco (wrapper, tetos, escopo com Supabase falso, dicionário ×
  `definitions.ts`) + 9 no lab **como `chat_readonly`** (`CHAT_DATABASE_URL` de lab):
  select, 501 → truncado, 42601, 42703 com a mensagem do Postgres, `public.*` → 42501,
  `pg_sleep(20)` → 57014 em < 13 s, **`SET LOCAL` de 3 s cancela em ~3 s** (prova que o
  wrapper vale, não só o `ALTER ROLE`), token desconhecido → 0 linhas. Suíte inteira do
  backend: 507 passando.
- Armadilhas: o pool do asyncpg pertence ao event loop em que nasceu — teste que usa
  `asyncio.run` por chamada precisa criar e fechar o pool no mesmo loop; worktree novo
  não tem `backend/.env` (gitignored) e um teste antigo depende dele.

**Revisão de código do branch (2026-09-09, 8 buscadores, `high`) — o que mudou:**
- **Furo real**: `chat_open_scope`/`chat_close_scope` em `public` eram executáveis por
  `anon` e `authenticated` (default privileges do Supabase); a prova da migration olhava
  só o pseudo-papel `public`. Confirmado no lab; revogado e a prova passou a checar os
  três papéis **e** um inventário positivo (o papel alcança exatamente 4 views + 2
  funções em `public`+`chat` — que também prova que a 149 foi aplicada antes).
- **Fronteira de confiança**: `chat_open_scope(ator, packs, evento)` deriva tudo no
  banco; `scope.py` só traduz o jsonb. Cinco idas ao PostgREST viraram uma; a terceira
  cópia da regra de MQL em Python sumiu. Conflito de packs (`detect_pack_conflicts`) na
  criação da conversa.
- **Performance**: `chat.ads` partia de `public.ads` inteira (seq scan de 60 k anúncios
  de todos os usuários); agora parte do escopo e cai no índice — 15 ms. `chat.scope()`
  ganhou `ROWS 5 COST 10`; leads/MQL em uma lateral em vez de 3 subplans.
- **`.dockerignore` excluía `*.md`**: o dicionário não entraria na imagem (500 só em
  produção). Exceção + teste.
- **Sandbox**: `pool.acquire` esgotado era reportado como timeout de consulta (o modelo
  reescreveria uma consulta que não rodou) → `BUSY` próprio; `get_pool` dentro do try;
  `select …; -- comentário` aceito; um backstop de cliente só.
- **Hook**: `--diff-filter=A` não vê `git mv` — exatamente a correção de uma colisão;
  `--no-renames` + `core.quotePath=false`; provado com um branch temporário.
- **Teste S10 mentia**: sessões do mesmo papel são visíveis em `pg_stat_activity`
  (residual aceito no design); o teste passou a checar o invariante honesto.
- Rejeitados com verificação: `drill` "não existe" (o Manager lê `?drill=a:<nome>`),
  referências 147/148 (leitura anterior à renumeração), cursor server-side para bytes,
  `git fetch` no pre-commit.
- Lição de processo: um `git reset --hard` num teste de hook apagou as correções
  não commitadas — refeitas a partir dos scripts de patch. Teste de hook roda em
  worktree descartável (`git worktree add --detach`), nunca na árvore de trabalho.

---

## Passo 4 — Backend: agente e freios (2 dias)

**Entregável**: `llm_client.py` (`AsyncAnthropic`, `max_tokens`, cache breakpoints no
prefixo e no último `tool_result`), `agent_loop.py`, `tools/{run_query,
get_creatives, get_transcripts}.py`, `brakes.py` (kill switch, cota diária lida de
`chat_messages`, orçamento de entrada, lease por usuário), `cleanup` com
`anyio.CancelScope(shield=True)` (→ trocado por `asyncio.shield` + re-espera; ver estado).

**Testes que liberam** (`test_chat_agent.py`, cliente falso da Anthropic, sem rede):
teto de 15 voltas → `partial`; orçamento de entrada estourado → `partial`/`failed`
conforme haja texto; 3 falhas seguidas → encerra; `cancel_requested_at` → `cancelled`
entre voltas; 3 min → `failed`; cleanup roda mesmo com `CancelledError` (lease liberado,
`chat_close_scope` chamado); lease ocupado → 409 sem chamar a API; cota → 429 sem
chamar; `CHAT_ENABLED=false` → 503 sem chamar; `progress[]` gravado a cada volta;
`usage` gravado com custo; histórico reenviado só como texto; `title` extraído da 1ª
resposta.

**Estado em 2026-09-09 — feito** (`backend/app/services/chat/`):
- `llm_client.py`: `LLMClient` (Protocol) + `AnthropicLLMClient` (`AsyncAnthropic`,
  `max_retries=2`, timeout abaixo do teto do loop) + `parse_message` independente da SDK
  (`LLMReply`: texto, `tool_uses`, `stop_reason`, `usage` com `cost_usd` pelos preços de
  `CHAT_PRICE_*`). Só este módulo importa `anthropic`, e tarde.
- `tools.py`: as 3 definições (dicts) e a execução. `get_creatives` lê `chat.ads` pelo
  sandbox com o token (só anúncios do escopo; ids validados `^[0-9]{1,32}$` antes de
  entrar no SQL); `get_transcripts` resolve nomes pelo sandbox e lê o texto por service
  role filtrado pelos **donos do escopo** + nomes devolvidos (nunca por id inventado);
  resultado emoldurado como dado de terceiros. Nunca levanta: tudo vira `ToolOutcome`.
- `store.py`: `ChatStore` (Protocol) + `SupabaseChatStore` 1:1 com as tabelas/RPCs da
  150 (sem lógica). `brakes.py`: kill switch 503, cota 429 (perguntas do dia desde a
  meia-noite de `CHAT_QUOTA_TIMEZONE`, `resets_at`), lease 409 com a mensagem em execução.
- `agent_loop.py`: `run_message(MessageJob)` — escopo por mensagem → prompt → histórico só
  texto (`rows_before_current` + `history_messages`: respostas + SQL usado, sem resultado,
  até `CHAT_HISTORY_MAX_CHARS`, turnos fundidos) → voltas com o breakpoint de cache no
  último `tool_result` (movido a cada volta) → cleanup blindado. Tetos: 15ª volta e 3
  falhas seguidas viram **volta final forçada** (`tool_choice: none` + instrução) →
  `partial`; orçamento de entrada → `partial`/`failed` sem gastar outra chamada;
  `max_tokens` → `partial`; 3 min → `failed`; `cancel_requested_at` entre voltas →
  `cancelled`; task cancelada → `cancelled`. Título da 1ª resposta (fallback: a pergunta).
- **Migration 150 ganhou `chat_claim_lease` / `chat_release_lease`** (a 150 ainda não
  está em produção, então entrou nela e não numa 151): claim atômico por `ON CONFLICT …
  WHERE busy_until <= now()`, release só pelo detentor. Teste `150_lease.test.sql` (7
  checagens; sabotagens "sem WHERE" → L2 e "release sem message_id" → L3 provadas).
- **Premissa do design derrubada**: `anyio.CancelScope(shield=True)` **não** segura um
  `task.cancel()` nativo que chegue durante o cleanup (experimento: 2º cancel → nenhum
  passo roda). Trocado por `_run_shielded` (`asyncio.shield` + re-espera, N cancels).
  Teste cancela duas vezes; sabotagem (cleanup sem blindagem) derruba só ele.
- Testes: 45 unitários novos (`test_chat_agent.py`, `test_chat_brakes.py`,
  `test_chat_tools.py`, dublês em `tests/_chat_fakes.py`) — cada item da lista acima é
  um teste, e 5 sabotagens do loop (shield, breakpoint, `tool_choice`, cancel, orçamento)
  derrubam cada uma o seu. Lab após reaplicar a 150: sandbox 27 checagens, lease 7,
  diferencial 0 divergências, 24 testes Python como `chat_readonly`. Suíte do backend:
  733 passando.
- Config nova: `ANTHROPIC_API_KEY`, `CHAT_PRICE_*`, `CHAT_HISTORY_MAX_CHARS`,
  `CHAT_CREATIVES_MAX_ADS`, `CHAT_TRANSCRIPTS_MAX_ADS`, `CHAT_TRANSCRIPT_MAX_CHARS`,
  `CHAT_QUOTA_TIMEZONE` (`ENV_TEMPLATE.md` atualizado).
- Fica para o passo 5: quem chama `run_message` (rota: freios → `insert` da pergunta e da
  linha `pending` → claim → 202 → `asyncio.create_task`), `SupabaseChatStore` contra o
  banco real, órfã → `failed` na leitura, regra de rate limit.

---

## Passo 5 — Rotas (1 dia)

**Entregável**: `routes/chat.py` — `POST /chat/conversations`, `GET
/chat/conversations`, `POST /chat/{id}/messages` (freios → claim → `pending` → 202 →
`asyncio.create_task`), `GET /chat/{id}/messages`, `GET /chat/{id}/messages/{mid}`
(marca `failed` se `pending` com lease vencido), `POST /chat/{id}/messages/{mid}/cancel`.
Regra em `rate_limit._RULES`. `schemas.ts` do frontend atualizado.

**Testes que liberam**: `test_chat_routes.py` com `TestClient` + agente falso: 202 e
polling até `complete`; órfã → `failed` na leitura; 409/429/503 nos freios; RLS —
usuário B não lê conversa de A (teste contra o lab com JWT falso).

**Estado em 2026-09-09 — feito** (`backend/app/routes/chat.py`, prefixo `/chat`):
- `GET /status` (ligado?, cota do dia, mensagem em execução) — a única rota que responde
  com o chat desligado. Todas as outras levam o kill switch como **dependência** de rota
  (503 antes da validação do corpo e de qualquer ida ao banco).
- `POST /conversations` (conflito de packs 409 → acesso pela mesma RPC do loop, aberta e
  fechada na hora, 404 se algum pack não é acessível → grava), `GET /conversations`,
  `GET /conversations/{id}`, `PATCH /conversations/{id}` (troca de evento grava uma linha
  de sistema no histórico).
- `POST /conversations/{id}/messages`: 503 → 404/409 (`pack_unavailable`) → 429 (cota)
  → cliente da API construído (sem chave = 503, nada gravado) → **claim do lease antes de
  gravar** (409 aponta `message_id` e `conversation_id` em execução) → zera
  `cancel_requested_at` → grava pergunta + linha `pending` (falha → solta o lease) → 202
  → `asyncio.create_task(run_message)`. Tasks deste worker ficam em `_tasks` só para
  cancelar rápido; a verdade é o banco.
- `GET .../messages` e `GET .../messages/{mid}` (polling): `pending` cujo lease do usuário
  não aponta para ela ou já venceu vira `failed` (`orphan`) na leitura (write-through).
  Sem `pending` na resposta, o lease nem é lido.
- `POST .../messages/{mid}/cancel`: grava `cancel_requested_at` (vale em qualquer worker,
  entre voltas) e cancela a task se for deste worker (o cleanup blindado grava
  `cancelled`). Mensagem já terminada: 200 sem efeito.
- Rate limit: `chat-message` e `chat-conversation` 20/min em `rate_limit._RULES`
  (polling e cancel no default).
- **150 ganhou grants explícitos** (`SELECT` a `authenticated`, `ALL` a `service_role`) e
  `REVOKE` de escrita de `anon`/`authenticated`: depender dos default privileges de quem
  roda a migration é armadilha — no lab as migrations rodam como `hookify_lab`, não como
  `postgres`, e `authenticated` nascia sem SELECT (a RLS nem chegava a ser testada).
  Teste `150_rls.test.sql` (7 checagens: A lê só o seu, não escreve, não executa o
  claim; sabotagens `USING (true)` e "sem RLS" derrubam).
- `schemas.ts`: tipos zod do contrato (`ChatConversation`, `ChatMessage`, `ChatStatus`,
  `ChatSendMessageResponse`, `ChatErrorDetail` com os `code`s). `tsc` e o checker do
  design system passam.
- Testes: 19 em `test_chat_routes.py` + 1 regra de rate limit; suíte do backend **752**.
  Lab: RLS 7, lease 7, sandbox 27 após reaplicar a 150.
- Lição de lab: a prova da 150 abortou porque uma função nova de outro branch nasceu
  executável por PUBLIC **no lab** — lá as migrations rodam como `hookify_lab`, e o
  default global da 149 é `FOR ROLE postgres`. Correção no lab (README) — em produção não
  acontece.

---

## Passo 6 — Frontend (2–3 dias)

**Entregável**:
- Renderer de markdown **novo** (`react-markdown` + `rehype-sanitize`, allowlist:
  sem `img`, sem HTML, links só `NEXT_PUBLIC_APP_URL`); teste unitário com payload
  malicioso (`![](https://x/?d=…)`, `<script>`, link externo) → nada renderiza.
- `components/chat/`: `ChatDrawer` (Sheet, expandir), `ChatHeader` (setup fixo +
  aviso de topbar), `ConversationList`, `MessageList`, `ProgressList` (crescente +
  contador), `Composer` (desabilitado em `pending`), estados da tabela de §6.6 com o
  texto exato; ícone no topbar `hidden md:flex` + tooltip.
- `lib/chat/`: hooks TanStack (`refetchInterval` 1,5 s enquanto `pending`), store
  Zustand **não persistido**.

**Testes que liberam**: `npm run check:design-system` + `tsc --noEmit` (pre-commit);
testes do renderer; teste de componente dos estados (`partial` mostra banner, 409 mostra
link). Checklist manual: cada linha da tabela de estados provocada de verdade (kill
switch, cota, 409, cancelar, deploy no meio).

**Estado em 2026-09-09 — feito** (`frontend/components/chat/`, `lib/chat/`, `lib/hooks/useChat.ts`,
`lib/store/chatDrawer.ts`):
- **Drawer global** (`ChatDrawer`): `Sheet` novo em `components/ui/sheet.tsx` (Radix Dialog
  na borda, `z-overlay`/`z-modal`, `shadow-elevation-overlay`), ~480 px à direita em toda
  página autenticada (fora do onboarding), montado no `AppLayout`; "expandir" vira tela
  cheia em duas colunas (lista | chat). Estado em Zustand **não persistido**. Ícone
  "Analista" no topbar (`ChatTopbarButton`, `hidden md:flex`, tooltip) com ponto pulsante
  enquanto há resposta em andamento (`/status` refaz a cada 5 s só nesse caso).
- **Setup herdado do topbar** via `useFilters()` (packs selecionados, evento, período
  efetivo) + nomes/datas de `useClientPacks()`. Sem conversa: cabeçalho ao vivo; com
  conversa: a conversa manda. Packs/período mudados no topo → `InlineNotice` nomeando o
  que mudou + "Nova conversa"; evento mudado → `PATCH` automático (linha de sistema),
  uma vez por mudança, nunca durante uma resposta.
- **Transporte**: TanStack Query — `useChatMessages` com `refetchInterval` de 1,5 s
  enquanto houver `pending`; `useSendChatMessage` cria a conversa se preciso e insere
  pergunta + `pending` no cache na hora; cancelar = `POST /cancel`. Fechar o drawer não
  cancela.
- **Estados** (tabela do design 6.6) em `lib/chat/format.ts::describeMessageOutcome`:
  `partial` (por teto/orçamento/`max_tokens`/3 falhas) com banner e dica; `failed` por
  timeout ("Demorou demais.", conta na cota), por API/worker/órfã ("Não consegui
  responder agora." + "Tentar de novo" que pré-preenche a pergunta), por pack;
  `cancelled` ("Parado por você."). 409 → "Ainda estou respondendo em *[título]*" + "Ir
  para lá" + "Parar aquela"; cota → texto com reset à meia-noite e aviso discreto a partir
  de 35; `CHAT_ENABLED=false` → "O analista está em manutenção."; `pack_unavailable` →
  histórico legível, campo desabilitado, "Nova conversa".
- **Progresso** (`ChatProgress`): "Lendo sua pergunta…" até o 1º passo, lista que cresce
  (purpose ✓ linhas · tempo, erro destacado), contador de tempo decorrido; ao terminar
  colapsa em "3 consultas · 42 s", expandido mostra os passos e o SQL atrás de "ver
  consultas".
- **Renderer de markdown novo** (`ChatMarkdown`): `react-markdown` 9 + `remark-gfm`,
  **allowlist** de elementos (`unwrapDisallowed`, `skipHtml`), sem imagem, link só
  relativo do próprio Hookify (`isAllowedHref`: começa com `/`, não `//`, sem espaço);
  qualquer outro vira texto.
- Composer com `Textarea` novo em `components/ui/textarea.tsx` (Enter envia, Shift+Enter
  quebra, 4.000 chars), desabilitado com o motivo no placeholder.
- Contrato: `api.chat.*` em `endpoints.ts`; tipos em `schemas.ts`.
- Testes: `lib/chat/__tests__/format.test.ts` (9 testes: rótulos, período, tempos,
  resumo do setup, tabela de estados, política de links, erros estruturados).
  `tsc --noEmit`, `check:design-system` e `next build` passam (`next lint` não está
  configurado no repo — dívida pré-existente, fora deste plano).
- **Arranjo de teste local** (2026-09-09), sem tocar produção — roteiro em
  `documentation/chat-analista-teste-local.md`:
  - `backend/scripts/chat_local_lab.py`: `LabChatStore` + `LabSb` falam SQL com o
    `hookify_lab` no lugar do PostgREST (conversas, mensagens, lease, `chat_open_scope`,
    `detect_pack_conflicts`, `ad_transcriptions`); devolvem uuid/data como STRING, como o
    PostgREST devolveria. Recusa DSN do Supabase. **Fica fora de `app/`**: os scripts
    aplicam por monkeypatch, o código de produção não tem flag de dev.
  - `scripts/chat_smoke.py`: uma pergunta inteira pelas rotas (TestClient), com modelo
    **roteirizado** que emite SQL de verdade — custo zero — ou `--real`. Provado contra
    o pack de 76.872 linhas: 3 ferramentas, `complete`, lease solto, escopo apagado, 2,5 s.
  - `scripts/run_local_chat.py`: sobe o app em 127.0.0.1:8000 com o chat no lab (CORS do
    Next incluído) para testar a tela. Boot verificado: `/chat/status` 401 sem token, as
    6 rotas no OpenAPI, CORS de `localhost:3000`.
  - Armadilha: se já houver backend na porta 8000 (worktree principal, branch sem o
    chat), a tela recebe **404** nas rotas do chat — fechar aquele, ou `BACKEND_PORT=8010`.
- **Achado com dados reais: copy/headline faltam em 72% do inventário** (criativo
  dinâmico guarda o texto em `asset_feed_spec.bodies/titles`, que a coleta não pede;
  medido: resolver por `ad_name` recuperaria 0,08%). Dicionário e regras passaram a
  exigir "não tenho o texto deste anúncio" em vez de "o anúncio não tem texto", e a
  declarar sobre quantos anúncios a análise de texto falou. Memória:
  `ad_copy_missing_for_dynamic_creative.md`. Coletar esses textos é decisão de produto.
- **Segundo provedor (2026-09-10)**: `OpenAILLMClient` + `build_llm_client()` atrás da
  MESMA interface `LLMClient` (a dec. 10 previa exatamente isto). O loop, as ferramentas,
  o prompt e as rotas não mudaram uma linha; o cliente traduz o formato Anthropic que o
  loop fala para o Chat Completions e de volta (blocos do `system` concatenados,
  `tool_use` → `tool_calls`, `tool_result` → `role: "tool"` na ordem certa, argumentos
  como string JSON, `finish_reason` → `stop_reason`, `cached_tokens` → cache de leitura).
  Ligado por `CHAT_PROVIDER=openai` + `CHAT_OPENAI_MODEL`. Motivo: a API da Anthropic
  recusa **todos** os modelos com "Identity verification is required to continue" até a
  organização ser verificada — o chat ficaria bloqueado por uma pendência de conta.
  9 testes novos do adaptador; `scripts/chat_models_probe.py` diz o que cada chave
  alcança. O cache da OpenAI é automático, então os `cache_control` são ignorados lá.
- **Primeira resposta de verdade (2026-09-10)**, `gpt-5.6-terra` contra os dados do
  laboratório, pelo caminho completo: 2 voltas, uma consulta, 6–10 s, **US$ 0,004–0,013**
  por pergunta (cache da OpenAI pegou ~metade da entrada). O modelo seguiu as regras do
  dicionário sem ajuda — disse "CPR sem dado (0 resultados)" em vez de zero, e nomeou
  período e pack em toda afirmação.
  - **Limite do endpoint**: a família `gpt-5.6` recusa ferramentas junto com raciocínio no
    `/v1/chat/completions` ("use /v1/responses or set reasoning_effort to 'none'"), e o
    loop sempre manda as 3 ferramentas. O cliente aprende pela mensagem da API, repete
    uma vez com `none` e memoriza; `CHAT_OPENAI_REASONING_EFFORT=none` evita a ida e
    volta recusada. Raciocínio + ferramentas exigiria implementar `/v1/responses` — não
    feito, e só vale se a OpenAI virar o provedor definitivo.
  - **Regra nova no dicionário (a 3), descoberta pela primeira resposta ruim**: o "melhor
    hook rate" que ele deu era um anúncio com **1 play** (100%), enquanto os bons de
    verdade tinham ~52% com 112 mil e 324 mil plays. Ranking por razão agora exige
    mínimo no denominador e obriga a declarar o corte e o denominador do vencedor. Com a
    regra, a mesma pergunta passou a responder "66,0%, com 3.606 plays (corte: mínimo de
    1.000 plays)".
  - **Grão decidido (2026-09-11, idealizador): anúncio é o NOME**, como na aba Criativos;
    `ad_id` só quando o usuário pedir as variações. A coluna `anuncio` das três views
    passou a ser a chave do Manager (`coalesce(nullif(ad_name,''), ad_id)` — sem nome, o
    próprio id; no lab nenhum anúncio está sem nome, então nenhum número mudou), as
    ferramentas recebem nomes (por bind param: nome é texto de terceiros) e dicionário e
    regras mandam agrupar por nome e dizer quantas variações o anúncio tem. Motivo
    medido: os dois maiores anúncios do pack de teste têm 106 e 98 variações — por
    `ad_id`, cada um virava cem linhas. **Diferencial por nome contra a RPC do Manager
    (`group_by='ad_name'`): 0 divergências** em 77 e 198 anúncios × 24 métricas
    (incluindo o nº de variações), pack próprio e compartilhado; por `ad_id` segue 0.
  - **Raciocínio ligado (2026-09-11)**: `CHAT_PROVIDER=openai` passou a usar o Responses
    API (`OpenAIResponsesLLMClient`), que aceita ferramentas COM raciocínio. O raciocínio
    de uma volta vai para a seguinte criptografado (`store=False` +
    `include=reasoning.encrypted_content`, itens de saída reenviados crus): nada fica
    guardado na OpenAI e o modelo não perde o fio entre as consultas. O teto de saída por
    chamada sobe para 16.000 (`CHAT_OPENAI_MAX_OUTPUT_TOKENS`) porque o raciocínio conta
    dentro dele. O Chat Completions ficou como `openai-chat`, para modelo sem raciocínio.
    Pergunta real depois das duas mudanças: "ADNV186 … 52,3%, com 112.882 plays e 106
    variações (corte: ≥1.000 plays)" — idêntico à consulta de conferência; US$ 0,014,
    10 s. 17 testes novos (Responses: ida e volta do raciocínio; ferramentas por nome;
    bind param com aspas contra o lab).
  - **Critério de validação do usuário no chat (2026-09-13)**, pedido do idealizador: usar o
    critério dele ("o que um anúncio precisa ter para ser julgado") no lugar do corte
    genérico, e sempre mostrar o corte. `services/chat/criteria.py` traduz a árvore de regra
    (`user_preferences.validation_criteria`) para uma expressão de `having`, com a semântica
    do avaliador da tela copiada regra a regra (sem dado não casa nem com a contrária; % na
    escala digitada; condição malformada ignorada; tolerância 0,0001; o `Number()` do
    JavaScript). Lido a cada mensagem e posto no setup com o `having` pronto. v1 só
    métricas: campo de dimensão (tags, status, pack…) não é aplicado pela metade — o modelo
    usa o corte padrão e diz por quê. **Diferencial contra o avaliador REAL da tela** (tsx,
    `frontend/scripts/criteria-eval.ts`, `supabase/tests/150_criterio_diferencial.py`): 219
    critérios × 77 e 198 anúncios, **0 divergências**.
  - **Métrica de vídeo em anúncio de imagem (2026-09-14, correção do idealizador)**: o ADNI90
    vencia o ranking de hook com 100% vindo de 1 play. Diagnostiquei como "falta piso de
    amostra na métrica" e cheguei a pôr uma segunda peneira (plays ≥ 1.000) — **errado**: o
    ADNI90 é IMAGEM, e a Meta às vezes manda métricas de vídeo em imagem (no lab, 58 de 971
    imagens com plays, até 1.713). Métrica exclusiva de vídeo (hook, hold, scroll stop, 50%,
    75%, plays, thruplays, curva) não se aplica a imagem. A peneira extra saiu; a regra 3
    voltou a ser só o critério do usuário, sempre declarado. Onde mudou:
    - `chat.ad_daily` entrega as colunas de vídeo NULL quando o nome é imagem (`tipo_midia`,
      vídeo > imagem entre as variações, como a v145). A 1ª versão resolvia o tipo por linha
      (LATERAL) e o ranking de hook levou 16,6 s (limite 10 s); com a junção por nome, 0,3 s.
    - Tela: `getMetricNumericValueOrNull` devolve null para métrica `requiresVideo` em
      `media_type === "image"` — a exibição já fazia isso (ícone de formato), a leitura (filtros,
      critério, Boards) não. **plays e thruplays passaram a `requiresVideo`**: antes eram
      tratados como contagem ("0 plays num estático é fato").
    - Mesma leva, a incoerência que o diferencial do critério achou: website_ctr,
      connect_rate, page_conv, cpm e frequency liam o 0 que a RPC fabrica com divisor zero;
      agora divisor presente e zero = sem dado (divisor ausente continua não sendo zero).
    - Diferenciais refeitos: views × RPC zero divergências (1.454 e 22 imagens conferidas com
      vídeo NULL); critério × avaliador real da tela zero divergências.
  - **Fora do chat, ainda exposto (investigado, não corrigido)**: G.O.L.D.
    (`goldClassification.ts`), oportunidades (`opportunity.ts`) e plano de ação
    (`actionPlan.ts`) leem `ad.hook` etc. direto, sem `getMetricNumericValueOrNull` — o
    conserto da leitura não chega neles. No lab (critério impressões > 3000): 29 criativos de
    imagem validados trazem plays; 21 com "hook acima da média" do pack. Média global de hook
    praticamente não muda sem as imagens (máx. 0,005 p.p.). As médias e somas do cabeçalho do
    Manager e dos Boards (`computeManagerAverages`) já passam pela leitura e seguem a regra
    (o atalho de scroll stop, que lia o campo cru, também); a RPC nos grãos campanha/conjunto
    ainda soma os plays espúrios (ruído desprezível). Decisão pendente do idealizador.
- **Não testado ainda contra o Supabase**: `SupabaseChatStore` (PostgREST) e a RLS na
  prática exigem 149/150 em produção — é o passo 7.

---

## Passo 7 — Uso interno e medição (2 semanas)

- Usar de verdade; a cada semana: `select sum(cost), avg(cost), percentile_disc(0.9)…
  from chat_messages`, taxa de cache (`usage.cache_read / input`), `pg_stat_activity` em
  pico, mensagens `partial`/`failed` e seus motivos, perguntas que o modelo não soube
  responder (candidatas a ferramenta pronta).
- Ajustar tetos, prompt e exemplos. Só depois: decidir os itens de produto (§6.8 —
  custo por tier, ZDR, `work_mem`, devolver cota em falha nossa).

---

## Fora deste plano (backlog do design §4)
Mobile, sugestões de pergunta, `manager_ranking`, gerador do dicionário, renomear/
arquivar, contexto de tela, mídia, MCP externo, Python.

## Rollback por passo
- 149: `147_rollback.sql` (grants de volta).
- 150: `drop schema chat cascade; drop role chat_readonly; drop table chat_*` — nada do
  app depende delas até o passo 5.
- 3–6: código atrás de `CHAT_ENABLED=false` (503) e ícone escondido por flag
  `NEXT_PUBLIC_CHAT_ENABLED`; desligar não exige deploy de banco.
