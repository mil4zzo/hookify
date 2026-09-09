# Chat Analista — design validado

Registrado em 2026-09-08, ao fim de uma sessão de brainstorming. Este documento é a
**spec de referência** da feature: entendimento, assunções, log de decisões e o design.
Nada aqui foi implementado ainda.

---

## 1. Entendimento

- **O que**: uma área de chat no Hookify onde o usuário conversa com um modelo de
  linguagem (Claude) sobre os dados dos seus packs — perguntas factuais ("qual",
  "quanto", "quando") e análise ("por quê", "o que os melhores têm em comum").
  **Só leitura na v1**; ação na Meta fica pra depois.
- **Por quê**: transformar dado já carregado em resposta em linguagem natural,
  inclusive cruzamentos que nenhuma tela faz (número × copy × transcrição).
  Alinha com o norte "motor de ação, não dashboard" (read-only-first).
- **Pra quem**: idealizador/equipe primeiro, **desenhado pra virar feature de produto
  sem reescrita** — passa pelo mesmo controle de acesso do usuário desde o dia 1.
- **Como o modelo faz conta**: ferramentas prontas (RPCs oficiais) quando existem;
  SQL livre **só sobre views curadas** + **dicionário de métricas** escrito à mão no
  backend, amarrado a `definitions.ts` por teste.
  O Postgres é a calculadora; o erro do modelo é semântico (qual linha, qual fórmula),
  não aritmético — então a defesa é resolver a semântica *antes* dele escrever SQL.
- **Escopo de uma conversa**: setup gravado na criação = packs + evento de conversão
  + período, herdado do topbar. Packs e período imutáveis; evento pode trocar.
  Quer outro recorte → nova conversa.
- **Dados visíveis (v1)**: rollup (métricas, leads, MQL), hierarquia
  campanha/adset/anúncio, criativo (nome, copy, headline, tipo de mídia), transcrição,
  link pra página do anúncio no Hookify.
- **Experiência**: "analista que demora" — Opus, 30–90 s, várias consultas por
  pergunta, UI mostra o que ele está fazendo.
- **Persistência**: conversas e mensagens no banco, com o setup.
- **Fornecedor**: Anthropic direto, atrás de uma interface fina nossa (`LLMClient`).

## 2. Assunções

- Dados saem pra API da Anthropic sob os termos da API (sem treino, retenção curta).
  Aceito na fase interna; **política de privacidade revisada antes de virar produto**
  (e enquadramento "processador sob contrato" frente às regras da Meta).
- Sem limite de custo por usuário nem gate de tier na v1; entra com o tier.
- Papel de banco só-leitura dedicado (`chat_readonly`) — a criar por migration,
  separado do `service_role`.
- Prompt caching da Anthropic pro bloco estático do prompt (assunção de custo).
- "Link da mídia" na v1 = link pra página do anúncio no Hookify, não pro CDN da Meta
  (URL de vídeo é perecível).
- Teto de 500 linhas / ~40 KB por consulta é guarda-corpo ajustável, não muro.

## 3. Fora de escopo (v1)

Ação na Meta; modelo olhando imagem/vídeo; tags, boards e colunas customizadas da
planilha (`custom_hist`, migration 140); multi-fornecedor; MCP exposto pra fora do
Hookify; chat rápido/modo duplo; troca de packs/período dentro da conversa; sugestões
de pergunta prontas; anexos; compartilhar conversa; retenção automática; mobile
(desktop-only).

## 4. Backlog (ideias registradas, não v1)

- **Contexto de tela**: o modelo saber o que o usuário está vendo (linhas
  selecionadas, filtro ativo, página) — em qualquer página do app, não só no Manager.
  O drawer global é o desenho que permite isso.
- **Modelo vê a mídia**: mandar thumbnail pro Claude ("os 5 melhores têm rosto em
  close"). Imagem sim, vídeo não; custa tokens por imagem.
- **MCP pra fora**: as ferramentas são funções Python; um adaptador MCP em cima
  expõe o Hookify pra Claude Desktop/outros agentes sem reescrever nada.
- **RPC do Manager ler das views `chat.*`**: uma tradução só dos arrays de
  conversão/leadscore, em vez de duas.
- **Execução de código (Python)** em cima do resultado do SQL — só se aparecer
  demanda por estatística que SQL não faz bem (regressão etc.).
- **Mobile**: ler conversas no celular (tela cheia, uma coluna), sem criar.
- **Sugestões de pergunta** no vazio, a partir das perguntas mais frequentes gravadas.
- **Ferramentas prontas novas** a partir do que as pessoas perguntam (o `tool_calls`
  gravado por mensagem é o insumo).

## 5. Log de decisões

| # | Decisão | Alternativas | Por quê |
|---|---|---|---|
| 1 | Começa interno, desenhado pra produto | só interno; produto já | Não tomar decisão que trave o produto (acesso via usuário, não service_role) sem pagar o custo de produto agora |
| 2 | Leitura primeiro (fatual + análise); ação depois | só fatual; incluir ação | Norte read-only-first; ação exige outro nível de confiança |
| 3 | Ferramentas prontas + SQL livre **só sobre views curadas** + dicionário | só ferramentas; só SQL livre | Só ferramentas não escala em cobertura; SQL cru erra semântica (pack map duplica gasto, conv arrays, MQL por pack). Views resolvem a semântica antes do modelo |
| 4 | O Postgres é a calculadora (não Python) | execução de código | Aritmética nunca foi o problema; SQL agrega sem errar. Python fica pro backlog |
| 5 | Conversa atrelada a setup do topbar (packs + evento + período); só o evento muda | um pack por conversa; todos os packs; setup editável | Mesmo contrato do Manager; evita "o que estamos analisando afinal?"; histórico legível |
| 6 | Cerca dura = packs × [min `date_start`, max `date_stop`]; período do topbar é só o foco padrão | período como cerca; período como padrão com exceção | Fora das datas do pack não existe dado — cerca natural; comparação com o passado é a pergunta mais comum de análise |
| 7 | Experiência "analista que demora" (Opus) | chat rápido; modo duplo | Valor máximo pra validar a ideia; custo entra com o tier |
| 8 | v1 = rollup + hierarquia + criativo + transcrição + link do anúncio | só rollup; tudo (tags, boards, planilha) | Transcrição × número é o que ninguém faz e o dado já existe; o resto é fase 3 |
| 9 | Conversas persistidas (2 tabelas) | efêmero | Setup atrelado perde sentido sem histórico; "o que perguntam" é insumo de produto |
| 10 | Anthropic direto atrás de `LLMClient` fino | LiteLLM; multi-fornecedor | Tool use maduro + prompt caching; trocar é um arquivo |
| 11 | Navegação = drawer global com modo tela cheia; sem página própria | página `/chat`; só drawer | Topbar é global → chat é global; tela cheia substitui a página; abre porta pro "contexto de tela" |
| 12 | Conversa pertence ao **autor**; escopo = pares (pack, owner) | conversa do dono do pack | Pack compartilhado guarda dado sob o dono; conversa sob quem pergunta; o dono nunca vê |
| 13 | Acesso re-resolvido **a cada mensagem** via `resolve_pack_access` | trigger de revogação invalida conversas | Custo: milissegundos contra 30–90 s de mensagem; trigger = segunda verdade com N caminhos de revogação (mesma lição do `refresh_status`). Regra geral: verificação barata na leitura > invalidação por evento |
| 14 | Arquitetura A: agente com ferramentas no backend (loop de tool use); **transporte = job + polling** (revisado) | B: MCP server formal; C: text-to-SQL de passo único; SSE | Tudo no plumbing existente; multi-passo real; A vira B depois sem reescrever. SSE arrastava Cloudflare 100 s, Traefik, GZip, fetch sem refresh e cleanup cancelado (restrições #2, #7) |
| 15 | Views (lente, zero storage), não tabelas pré-calculadas; grão **anúncio × dia** deduplicado; numeradores aditivos | materializar `resultados`/`mql` no rollup; grão pack × anúncio × dia | `resultados` depende do evento e `mql` do corte mutável — não dá pra gravar; grão por pack duplica gasto em packs sobrepostos (revisão #5); soma/soma evita média de médias (revisão #11) |
| 16 | **(revisada)** Sandbox: conexão direta (`asyncpg`) como papel de login `chat_readonly` sem membership; escopo por token em `chat.query_scopes` lido por `chat.scope()`; READ ONLY; timeout como statement próprio; SQL embutido como subquery | RPC SECURITY DEFINER + `SET LOCAL ROLE` + temp table (design original); blocklist de palavras | Original era inexecutável (`SET ROLE` é proibido em SECURITY DEFINER) e escapável (`set_config('role','service_role')` via `authenticator`); temp table vaza no pool; timeout setado dentro da função não vale para a chamada corrente (revisão #1–#4) |
| 17 | **(superada pela 30)** Dicionário gerado de `frontend/lib/metrics/definitions.ts` (+ campo `sqlFormula`) por script no pre-commit — substituído por dicionário à mão + teste de chaves na revisão de restrições | texto escrito à mão no backend | Motivação original: fonte única com os tooltips; a revisão mostrou que o teste de chaves dá a mesma garantia com 1/10 do código |
| 18 | Ferramentas v1: `run_query`, `get_creatives`, `get_transcripts` (`manager_ranking` **diferida**) | tudo via SQL; RPC como ferramenta | Copy/transcrição fora da view (tamanho); paridade com a tela vem do diferencial, não de uma segunda calculadora (restrição #7) |
| 19 | Loop: teto 15 voltas, 3 min, 3 falhas seguidas por ferramenta, cancelamento entre voltas | sem teto | Loop sem teto roda sem fim e custa |
| 20 | Resultado bruto das consultas **não** é gravado nem volta no histórico; só query + resumo | gravar tudo | Query é reproduzível; conversa longa não incha |
| 21 | **(revisada 2×)** Mensagem `pending` criada no claim; **lease por usuário** com expiração fixa (3 min, sem renovação) + `cancel_requested_at`; órfã vira `failed` na leitura | `running` sem expiração; lease por conversa; renovação a cada 30 s | Sem lock, duas abas intercalam mensagens (cético #7); lease por usuário também é freio de custo (restrição #4); renovação de dentro de task cancelável renova loop morto (restrição #5); órfã detectada na leitura = verdade lida |
| 22 | Corte de MQL único por mensagem via `resolve_pack_mql_leadscore_min`; `mql` NULL quando indefinido | corte por pack dentro da view | A tela recusa somar cortes divergentes; NULL ≠ 0 (revisão #6) |
| 23 | Evento resolvido pelo backend com a normalização da RPC (`conversion_keys`); razão 0/0 = NULL = "sem dado" | fórmula ingênua; zero fabricado | A RPC devolve 0 internamente, mas a **tela** já mostra "—"/sem dado; NULL no chat é paritário com a tela (cético #9, usuário #5) |
| 24 | Cerca derivada por mensagem das datas atuais dos packs | cerca gravada na criação | `auto_refresh` avança `date_stop` todo dia; conversa ficaria cega para ontem (revisão #13) |
| 25 | Caminho do chat 100% async | reusar cliente síncrono dentro do loop em background | Bloquearia o event loop do worker para todo o app (revisão #8) |
| 26 | Renderer de markdown **novo** com sanitização por allowlist (sem imagem/HTML, links só Hookify) — não existe renderer no frontend; `/docs` só gera markdown para copiar | renderer permissivo; texto puro sem markdown | Dado de pack compartilhado é texto de terceiro → exfiltração por URL (revisão #14) |
| 27 | `REVOKE USAGE/EXECUTE … FROM PUBLIC` em `public`, migration própria, testada no lab antes | confiar em "sem grant = sem acesso" | Postgres concede EXECUTE a PUBLIC por default; 26 funções SECURITY DEFINER (inclusive a RPC do Manager com `p_user_id` livre) eram executáveis por qualquer papel — leitura cross-tenant (restrição #6) |
| 28 | Pool 1 por worker, `min_size=0`, `statement_cache_size=0`; subir só com medição | 4 por worker | Banco Micro com 60 conexões já caiu por esgotamento em 2026-08-24 (restrição #1) |
| 29 | Freios de custo: 1 loop por usuário, cota diária, `max_tokens`, orçamento de entrada, kill switch, rate limit, limite no console; cache no último `tool_result` | só tetos do loop | Sem eles um loop caro ou N conversas paralelas passam despercebidos (restrição #4) |
| 30 | Dicionário escrito à mão + teste de chaves (gerador diferido) | gerador a partir de `definitions.ts` no pre-commit | Mesma garantia com 1/10 do código; a fórmula é validada pelo diferencial (restrição #7) |
| 31 | Papel criado sem senha na migration; senha fora do git | `PASSWORD` no arquivo | Migration é versionada; não há precedente de segredo em migration e não deve haver (restrição #8) |
| 32 | Custo como produto (~R$800/usuário/mês a 10 msg/dia) registrado como fato aberto | decidir tier agora | Decisão de produto, fora do escopo desta revisão (restrição #4) |
| 33 | Evento trocado no topbar aplica-se à conversa aberta (linha de sistema); packs/período disparam aviso + "nova conversa" | tudo dispara aviso; nada se aplica | O idealizador já tinha dito "no máximo o evento"; o doc estava contraditório (usuário #1) |
| 34 | Status `partial` para teto de voltas/orçamento, com banner | entregar como `complete` | Única situação em que o usuário receberia algo errado sem sinal (usuário #4) |
| 35 | Vocabulário paritário com a tela: "sem dado", "indisponível" + frase do topbar por papel, frase da dedup, frase do reach; "foco/cerca" nunca na UI | palavras novas do chat | Palavra nova para o mesmo fato destrói confiança (usuário #2, #5) |
| 36 | Domínio inclui gerar copy/criativo a partir dos dados; fora = sem relação + ações na Meta | só análise | Recusa logo após ler as headlines pareceria arbitrária; "só leitura" é sobre a Meta, não sobre texto (usuário #7; confirmado pelo idealizador) |
| 37 | v1 desktop-only; store do drawer não persistido | mobile de leitura; store persistido por user | Sem topbar no mobile não há setup a herdar; máquina compartilhada em agência (usuário #6, #12; confirmado pelo idealizador) |
| 38 | Cota reseta à meia-noite de Brasília; "tentar de novo" conta; campo desabilitado na conversa em execução (409 só para outras) | UTC; 409 como anti-duplo-envio | Reset invisível vira "às vezes funciona"; 409 não é mecanismo de UI (usuário #3, #8) |

## 6. Design

### 6.1 Arquitetura e o caminho de uma pergunta (revisado: job + polling)

```
Drawer (Next.js)                 FastAPI                          Anthropic API
────────────────                 ───────                          ─────────────
POST /chat/conversations  ────►  grava setup (packs, evento,
  {packs, evento, período}       período) → id

POST /chat/{id}/messages  ────►  freios ANTES de tudo: kill switch → 503,
  {texto}                          cota diária → 429, rate limit
                                 claim do lease do USUÁRIO (409 se ocupado)
                                 cria a linha do assistente (status=pending)
  ◄──── 202 {message_id}
                                 dispara o loop em background (asyncio task)
                                   • resolve acesso (resolve_pack_access)
                                   • abre escopo (token em chat.query_scopes)
                                   • system prompt + setup + histórico
                                 ┌─ loop (máx. 15 voltas) ──────►  Claude decide:
                                 │   executa ferramenta               tool_use / texto
                                 │   grava progress[] na linha pending
                                 └─────────────────────────────
                                 grava content + tool_calls + usage; status=complete
GET /chat/{id}/messages/{mid}    (polling a cada 1,5 s enquanto pending)
  ◄──── {status, progress[], content?}
```

**Backend** (`backend/app/`):
- `routes/chat.py` — criar conversa, listar, enviar mensagem (202 + id), ler
  mensagem (polling), ler histórico, cancelar.
- `services/chat/llm_client.py` — interface fina sobre `AsyncAnthropic`:
  `chat(messages, tools, system) → resposta` (com `max_tokens` e cache breakpoints).
  Dependências novas: backend `anthropic`, `asyncpg`; frontend um renderer de markdown
  com sanitização (`react-markdown` + `rehype-sanitize` ou equivalente).
- `services/chat/agent_loop.py` — o loop com tetos, freios e cancelamento cooperativo.
- `services/chat/tools/` — uma função por ferramenta + schema JSON.
- `services/chat/prompt.py` — monta o system prompt (regras + `metrics_dictionary.md`
  + setup).
- `services/chat/metrics_dictionary.md` — escrito à mão; teste garante que o conjunto
  de métricas bate com `frontend/lib/metrics/definitions.ts`.

**Por que job + polling, não SSE**: é o padrão que o app já usa (`JobTracker`,
refresh de pack) e elimina cinco riscos de infra de uma vez — corte de 100 s do
Cloudflare em `hookifyads.com/api`, timeouts do Traefik (config fora do repo), buffer
do `GZipMiddleware`, `fetch` fora do Axios (sem refresh-and-retry de 401) e cleanup
cancelado junto com o gerador. Fechar a aba não mata a resposta (como o refresh).
Perde-se só o efeito "digitando"; o progresso ("consultando gasto por anúncio…")
continua ao vivo via `progress[]`.

**Escopo de acesso**: a cada mensagem o backend roda `resolve_pack_access(pack_ids,
user_id)` e obtém pares (pack_id, owner_id). Pack compartilhado guarda dado sob o
dono. Toda ferramenta recebe esse escopo já resolvido; o modelo nunca recebe nem vê
`user_id`. Pack revogado → some do escopo, conversa marcada `pack_unavailable`, modelo
avisado.

**Estado em memória**: só a task do loop em execução, no worker que a recebeu — e
tudo que importa (lease, progresso, resultado) vai pro banco a cada volta. Deploy
(`--timeout-graceful-shutdown 50`) mata loops com mais de 50 s: a linha fica
`pending` com lease vencido e quem a lê marca `failed` (ver 6.5).

### 6.2 Sandbox SQL e views curadas (revisado após a revisão cética)

Schema `chat` (migration). O modelo só conhece esse schema.

**Execução**: o SQL do modelo roda numa **conexão direta ao Postgres** (`asyncpg`,
pool de **1 conexão por worker** — `min_size=0`, `statement_cache_size=0`, dec. 28 —
com semáforo), como papel de **login** `chat_readonly` — fora do
PostgREST e fora do `service_role`. O papel:
- não é membro de nenhum outro papel (`SET ROLE`/`set_config('role', …)` = permission
  denied); `NOBYPASSRLS`, `NOCREATEDB`, sem `CREATE` em schema algum;
- só tem `USAGE` em `chat` e `SELECT` nas views de `chat`; nenhum privilégio em
  `public`. Nomear `ad_metrics` → "permission denied";
- `ALTER ROLE … SET statement_timeout = '10s', work_mem = '32MB',
  default_transaction_read_only = on, search_path = chat`.

**Escopo por token** (sem temp table, sem estado de sessão — funciona no pooler em
transaction mode): a cada **mensagem** o backend grava uma linha em
`chat.query_scopes(token uuid, pairs jsonb, conv_key_id int, mql_cut numeric,
fence_start date, fence_stop date, expires_at)` via service role — a cerca é a
derivada **naquela mensagem** (dec. 24) e `chat.ad_daily` a usa como filtro de `date`
(defesa em profundidade; o dado fora dela não existiria de qualquer forma) — (token aleatório
de 128 bits, expira em 5 min, apagada ao fim da mensagem). Cada `run_query`:
1. `BEGIN` (read only); `SET LOCAL statement_timeout = '10s'` — statement próprio,
   anterior ao do modelo, portanto vale para ele;
2. `select set_config('app.chat_scope_token', $1, true)` — token como bind param;
3. `select jsonb_agg(t) from (select * from (<sql>) q limit 501) t` — o SQL do
   modelo embutido como subquery: `;`, DDL, DML (inclusive `WITH … DELETE`, que só
   é permitido no topo) e comentário aberto viram erro de sintaxe;
4. `asyncpg` com `timeout=12` envia cancel ao servidor se o cliente desistir.

As views filtram por `chat.scope()` — função `SECURITY DEFINER STABLE` que lê a
linha de `chat.query_scopes` cujo token é o do GUC e não expirou. `chat_readonly`
não lê `chat.query_scopes`. Se o modelo chamar `set_config('app.chat_scope_token',
…)` dentro da subquery, aponta para um token que não existe → 0 linhas. É o mesmo
mecanismo com que o PostgREST passa as claims do JWT.

**Views** (lentes sobre `ad_performance_daily` + `ads` + `parent_entities` +
`ad_transcriptions`; zero storage). **Pós-migration 145** (2026-09-07): o rollup tem
`pack_id` na chave — a view lê `ad_performance_daily.pack_id` direto e **não** toca
`ad_metric_pack_map` (que vai sair na fase 2 da 145). `schema.sql`/`schema_map.md`
estão regenerados pós-146; a RPC vigente do Manager é
`fetch_manager_performance_base_v145`.

| View | Grão | Colunas principais |
|---|---|---|
| `chat.packs` | 1 por pack do escopo | nome, `date_start/stop` **atuais**, moeda, evento, `mql_leadscore_min` |
| `chat.ads` | 1 por anúncio | nome, campanha/adset (id+nome), conta, moeda, status, tipo de mídia, `url_hookify`, `tem_transcricao` — mídia e transcrição resolvidas por **`ad_name`** contra os owners do escopo, regra "transcrito ganha" (igual à RPC) |
| `chat.ad_daily` | **1 por pack × anúncio × dia** (o grão do CTE `keys` da v145 — ver nota abaixo) | `packs text[]` (nomes dos packs que o contêm), moeda, spend, impressions, clicks, inline_link_clicks, lpv, plays, thruplays, reach, **numeradores aditivos**: `hook_wsum` (= hook_value·plays), `scroll_stop_wsum`, `hold_wsum`, `p50_wsum`, `p75_wsum` (a tela mostra `round(sum/plays)` — o `round()` do Postgres, meio para cima), `freq_wsum` (= frequency·impressions); `leads`, `leadscore_soma`, **`mql`** (NULL quando o corte é indefinido), **`resultados`** (valor do `conv_key_id` do token) |
| `chat.ad_daily_events` | 1 por anúncio × dia × evento | `evento`, `valor` — só quando o modelo precisa de outro evento |

**Grão e dedup (corrigido ao ler a v145 no passo 2)**: desde a 145 a RPC **não
deduplica nada** — o CTE `keys` lê `ad_performance_daily` por (owner, pack, dia) e
cada pack tem a sua linha; sobreposição entre packs é bloqueada na seleção
(`detect_pack_conflicts`) e o setup herda essa seleção. A view faz exatamente o
mesmo: uma linha por pack × anúncio × dia, com `pack_id`/`pack` na linha.
`sum(spend)` sem filtro = o total que a tela mostra para a mesma seleção; "por pack"
é `where pack = 'X'`. Provado pelo diferencial (0 divergências em 10.744 anúncios,
pack próprio e compartilhado).

**Limites**: 500 linhas / ~40 KB é limite de **saída** (contexto do modelo). O teto
de **custo** é `statement_timeout` × tamanho do pool. `reach` não é aditivo — a tela
soma; o dicionário manda dizer "aproximado".

**Gate de performance (passo 1)**: soma por anúncio de 3 packs × 90 dias via
`chat.ad_daily` < 2 s no `hookify_lab`, frio e quente; senão a view não sobe
(MATERIALIZED CTE / lateral estreita como na RPC são as ferramentas, não
pré-cálculo).

Risco residual aceito (BAIXO): `pg_proc.prosrc`/`pg_views` são legíveis por qualquer
papel — o modelo pode ler o corpo das RPCs. Código não é dado de usuário.

Risco residual aceito (BAIXO, um papel só): todo usuário do chat é a mesma sessão
`chat_readonly` (no máximo 4, uma conexão por worker). Sessões do **mesmo** papel
enxergam o texto SQL umas das outras em `pg_stat_activity` (literais com nomes de pack e
anúncio) e `pg_cancel_backend` vale entre elas. Sessões de outros papéis ficam ocultas
(testado). Um papel por usuário resolveria e não cabe na v1; reavaliar como produto.

**Fronteira de confiança é o banco** (revisão de código do passo 3): `chat_open_scope`
recebe `(ator, packs, evento)` e deriva acesso, dono, datas atuais, evento normalizado e
corte de MQL **dentro** da RPC (SECURITY DEFINER, só `service_role` — e revogada de
`anon`/`authenticated`, que em `public` herdam EXECUTE pelos default privileges do
Supabase). O Python não consegue cunhar token para pack que o ator não lê, e não existe
segunda cópia da regra de MQL. Packs sobrepostos são recusados na **criação** da
conversa (`detect_pack_conflicts`, custo 1,3–2,4 s), não por mensagem.

Risco residual aceito (MÉDIO): `work_mem` é USERSET — `set_config('work_mem', …, true)`
dentro da subquery sobe a memória de **uma** consulta, e não há como proibir para
não-superuser. Teto real = `statement_timeout` 10 s × 1 conexão por worker (≤ 4
consultas simultâneas). **Reavaliar antes de virar produto** (copy de terceiro no
prompt + banco Micro de 1 GB).

### 6.3 Dicionário de métricas e prompt

- `metrics_dictionary.md` é **escrito à mão** no backend (diferimento aceito na
  revisão de restrições): por métrica, significado (copiado das descrições de
  `definitions.ts`), fórmula **sempre soma/soma** sobre `chat.ad_daily` (ex.: CPMQL =
  `sum(spend) / nullif(sum(mql), 0)`; Hook = `sum(hook_wsum) / nullif(sum(plays), 0)`)
  e polaridade. `score` fica fora (não deriva do rollup); `reach` marcado não-aditivo.
- Teste em pytest: o conjunto de chaves do `.md` = conjunto de `MetricKey` em
  `definitions.ts` (menos `score`) — drift de métrica nova/renomeada falha o teste. A
  fórmula em si é validada pelo diferencial (6.7), não por sincronia de texto.
- System prompt, em ordem: (1) papel e regras — números só de consultas; nunca some
  moedas; agregue no banco; métrica de vídeo não se aplica a imagem; cite período e
  pack em toda afirmação; ambiguidade → escolha a leitura mais provável e diga qual;
  fora do domínio → recuse e volte ao assunto. (2) dicionário — 26 métricas (as 27 chaves de `MetricKey` menos `score`) com
  significado + fórmula + polaridade, descrição das views, 3–4 exemplos de consulta.
  (3) setup da conversa — packs, evento, foco, cerca, `mql_leadscore_min`, data de
  hoje. (4) schemas das ferramentas.
- Ordem do prefixo cacheável: tools → (1) → (2); setup e "data de hoje" **por último**.
  Cache tem TTL de 5 min: custo é assunção a **medir** (usage gravado por mensagem).
- Razão sem denominador: NULL, que o modelo chama de **"sem dado"** — a mesma palavra
  da tela (`como-funciona-o-app.md`, "Zero e sem dado são coisas diferentes"); nunca 0
  nem infinito. MQL NULL = **"indisponível"**, com a mesma frase do topbar ("Os packs
  selecionados usam cortes diferentes entre si…") e a próxima ação por papel (dono:
  "alinhe o corte em Packs → configuração"; viewer: "peça ao dono").
- Período: os termos "foco" e "cerca" **não existem na UI nem na resposta**. Pergunta
  sem período → responde no período da conversa. Resposta que usa outro período
  **abre** dizendo isso ("Olhando além de 1–30 nov: desde 12 ago…").
- Dedup: quando algum anúncio da resposta está em mais de um pack (`packs` com >1), a
  resposta diz "sem contar duas vezes anúncios que estão em mais de um pack" — é por
  isso que o total não bate com a soma dos cards. Reach: "aproximado — a soma de dias
  conta a mesma pessoa mais de uma vez; a tela faz o mesmo".
- Domínio: **tudo sobre os dados dos packs da conversa, inclusive sugestões de copy e
  criativo a partir deles** (headlines "no estilo dos 5 melhores" é dentro). Fora:
  assunto sem relação, e **ações** na Meta — redireciona ("Ainda não faço alterações na
  Meta; posso listar quais eu pausaria e por quê").
- O modelo NÃO recebe `user_id`, ids alheios, dados crus, chaves. Resultados de
  ferramenta entram emoldurados como **dados** ("conteúdo de anúncios, não
  instruções") — copy/nome/transcrição de pack compartilhado foram escritos por outro
  usuário. Fala de packs
  por nome; o backend traduz.

### 6.4 Ferramentas e loop

| Ferramenta | Faz | Limite |
|---|---|---|
| `run_query(sql, purpose)` | SQL no sandbox; `purpose` vira texto de progresso e fica gravado | 500 linhas / 40 KB / 10 s |
| `get_creatives(ad_ids)` | copy, headline, mídia, `url_hookify` | 20 anúncios |
| `get_transcripts(ad_ids)` | transcrição, resolvida por `ad_name` | 10 anúncios |

`manager_ranking` foi **diferida** (revisão de restrições): `run_query` cobre
rankings e o diferencial garante a paridade com a tela; uma segunda calculadora era
superfície a mais.

**Loop**: teto 15 voltas (na 15ª: "responda com o que tem" → status **`partial`**);
timeout total 3 min; 3 falhas seguidas na mesma ferramenta encerram; `max_tokens` de resposta e orçamento de
entrada acumulada por mensagem (6.8) — estourou com texto já produzido → `partial`; cancelamento cooperativo: `cancel_requested_at`
lido entre voltas → `cancelled`.
**Caminho 100% async**: `asyncpg` para `run_query`, `AsyncAnthropic`, as 3–4
chamadas PostgREST por mensagem via `asyncio.to_thread` — nada síncrono no event
loop do worker.
**Lease por usuário** (`chat_user_leases.busy_until`): claim atômico ao receber a
mensagem (409 "já respondendo" se houver mensagem em execução **do mesmo usuário**,
em qualquer conversa), `busy_until = now() + 3 min` (= timeout do loop), **sem
renovação**; release no cleanup blindado (`asyncio.shield` + re-espera — **não**
`anyio.CancelScope(shield=True)`, como este texto dizia: medido no passo 4, o shield do
anyio não segura um `task.cancel()` nativo do asyncio que chegue durante o cleanup;
o 2º cancel matava lease e escopo no meio). Claim/release são RPCs da 150
(`chat_claim_lease` / `chat_release_lease`): `ON CONFLICT` trava a linha, então duas
abas ao mesmo tempo serializam; release só pelo detentor (`message_id`).
Histórico enviado à API é só texto (user/assistant); blocos `tool_use`/`tool_result`
de mensagens anteriores não são reenviados. Histórico: texto das respostas + queries
usadas, sem resultado bruto, até ~30k tokens.
**Cache**: prefixo estático (tools + regras + dicionário) com breakpoint, e **um
breakpoint no último `tool_result` de cada volta** — corta o custo típico em ~2×.
**Progresso**: a cada volta o loop grava `progress[]` na linha `pending`:
`{step, purpose, rows, ms, error?}`.

### 6.5 Persistência

**`chat_conversations`**: `id`, `user_id`, `title`, `created_at`, `updated_at`,
`archived_at`, `pack_ids uuid[]`, `action_type`, `focus_date_start/stop`,
`status` (`active | pack_unavailable`), `cancel_requested_at`.
A **cerca não é gravada**: é derivada a cada mensagem das datas atuais dos packs
(packs com `auto_refresh` ganham dias novos). RLS por `user_id`.

**`chat_user_leases`**: `user_id` (PK), `busy_until`, `message_id`. Um usuário, um
loop por vez. Sem renovação; expira em 3 min.

**`chat.query_scopes`**: token, pares, `conv_key_id`, `mql_cut`, cerca, `expires_at`.
Uma linha por mensagem; apagada no cleanup; `chat.sweep_query_scopes()` no pg_cron
(molde do `sweep_stale_pack_refresh`, `cron.schedule` guardado por `IF EXISTS`) apaga
as vencidas que sobraram de crash/deploy. Escrita e remoção via o par de RPCs
`public.chat_open_scope()` / `public.chat_close_scope()`, SECURITY DEFINER, concedidas
só ao `service_role` (PostgREST não expõe o schema `chat`; a conexão `asyncpg` é
`chat_readonly` e não pode apagar).

**Pack revogado**: a conversa fica `pack_unavailable`; o histórico antigo **permanece
legível** (foi respondido quando havia acesso), o campo é desabilitado com aviso
nomeando o pack. Evento trocado no topbar com a conversa aberta: aplica-se à conversa
e grava uma **linha de sistema** ("Evento agora: Compra") no histórico.

**Mensagem órfã** (worker morto no meio): a linha do assistente fica `pending`; quem
lê (`GET` do histórico ou do polling) e encontra `pending` com o lease do usuário
vencido marca `failed` — verdade lida, mesmo princípio da decisão 13. Não há
`running` sem expiração em lugar nenhum.

**`chat_messages`**: `id`, `conversation_id`, **`user_id`** (desnormalizado, para a
RLS e o `sum(custo)` da cota diária), `role`, `content`, `created_at`,
`status` (`pending | complete | partial | failed | cancelled`), `progress jsonb`, `tool_calls jsonb`
(`{tool, input, output_summary, rows, duration_ms, error}`), `usage jsonb` (tokens,
cache, custo estimado, modelo, duração), `action_type` (vigente na mensagem).

Sem retenção automática na v1. `archived_at` fica reservado na tabela; UI de renomear
e arquivar é diferida (8.2 #7). Conversa típica ≈ 20–40 KB.

### 6.6 Drawer (revisado com a revisão do usuário)

- **Desktop-only na v1**: ícone no topbar, toda página autenticada, oculto no mobile
  como os filtros (`hidden md:flex`) — no celular não há topbar para herdar. Ler
  conversas no celular fica no backlog. Tooltip do ícone: "Analista".
- `Sheet` do shadcn, ~480 px; "expandir" → tela cheia em duas colunas (lista | chat).
  Estado em Zustand **não persistido** (abre sempre no vazio; máquina compartilhada em
  agência não vaza conversa de outro login).
- **Cabeçalho fixo** do drawer com o setup da conversa: "3 packs · Compra · Período:
  1–30 nov · histórico desde 12 ago". Abrir uma conversa da lista **não** altera o
  topbar. Antes da primeira mensagem (conversa ainda não criada) o cabeçalho segue o
  topbar ao vivo.
- Topbar muda com conversa aberta: packs/período → aviso nomeando o que mudou ("Você
  mudou o período no topo; esta conversa continua em 1–30 nov") + botão "nova
  conversa"; evento → aplica-se à conversa (linha de sistema). Nunca troca packs/período
  sozinho.
- **Vazio**: setup + campo + 3 linhas: o que ele enxerga (métricas, campanhas, copy,
  transcrições dos packs selecionados), o que não (imagens, alterações na Meta), e
  "respostas levam cerca de 1 minuto". Título "Nova conversa" até a 1ª resposta; o
  título definitivo vem **na própria 1ª resposta** (o prompt pede um campo `title` de
  até 6 palavras junto com o texto) — sem chamada extra ao modelo.
- **Enquanto responde**: estado inicial "Lendo sua pergunta…" antes do primeiro
  `progress`; **contador de tempo decorrido**; lista de progresso que **cresce**
  ("Consultando gasto por anúncio na semana… ✓ 212 linhas · 1,2 s"); campo da conversa
  aberta desabilitado ("Aguardando a resposta…"); botão "parar". Polling a cada 1,5 s.
- **Ao terminar**: colapsa em "3 consultas · 42 s"; expandido mostra `purpose` + linhas
  + tempo, passo com erro destacado; SQL atrás de "ver consulta".
- Resposta em markdown com um **renderer novo** (não existe renderer de markdown no
  frontend — `/docs` só gera markdown para copiar), sanitizado por allowlist: sem
  imagens, sem HTML cru, links só para o host do Hookify; `url_hookify` abre o
  detalhe. Sem isso, um copy malicioso num pack compartilhado vira canal de
  exfiltração por URL.
- Transporte: Axios normal (interceptor de auth e refresh de 401 valem). `POST` devolve
  202 + `message_id`; TanStack Query com `refetchInterval` de 1,5 s enquanto
  `pending`; "parar" = `POST /cancel`. Fechar o drawer ou a aba **não** cancela — a
  resposta estará lá ao voltar.
- Design system: alturas via `size`, `text-2xs`, `shadow-elevation-*`, `z-overlay`.

**Estados vistos pelo usuário** (texto em português + próxima ação):

| Estado | O usuário vê | Ação |
|---|---|---|
| `pending` | progresso crescente + contador | "Parar" |
| `complete` | resposta | — |
| `partial` (teto de voltas / orçamento) | banner acima da resposta: "Cheguei ao limite de consultas desta pergunta — a resposta é parcial." | "Pergunte algo mais específico" |
| `failed` por 3 min | "Demorou demais." | "Tente uma pergunta mais específica" (avisa que conta na cota) |
| `failed` por API/worker | "Não consegui responder agora." | "Tentar de novo" (conta na cota) |
| `cancelled` | "Parado por você." (progresso até ali fica visível) | campo liberado |
| 409 (outra conversa sua em execução) | aviso inline: "Ainda estou respondendo em *[título]*." | link para a conversa + "parar aquela" |
| cota diária (40; reseta à meia-noite de Brasília) | "Você usou as 40 perguntas de hoje. Volta à meia-noite." Aviso discreto a partir de 35. | — |
| `CHAT_ENABLED=false` | "O analista está em manutenção." | — |
| `pack_unavailable` | "O dono removeu seu acesso ao pack X." / "O pack X foi apagado." — histórico legível, campo desabilitado | "nova conversa" |
| 0 packs no topbar | botão desabilitado: "Selecione pelo menos um pack" | — |

### 6.7 Erros, bordas e testes

**Modelo resolve sozinho**: SQL inválido, coluna inexistente, timeout, truncado.
**Param a mensagem** (`failed` + "tentar de novo"): Anthropic indisponível/429 (2
retries exponenciais), worker caiu/deploy (detectado na leitura), 3 min, orçamento de
entrada estourado. **Não deixam nem começar** (resposta imediata, sem gastar): cota
diária atingida, `CHAT_ENABLED=false`, outra mensagem sua em execução (409).

**Bordas**: pack revogado/apagado → `pack_unavailable` (histórico legível); 0 packs →
botão desabilitado; moedas → agrupa; fora do domínio → redireciona (6.3); injeção via
nome de anúncio → sandbox + renderer são a defesa; sem transcrição →
`tem_transcricao = false`; anúncio em >1 pack → frase da dedup.

**Testes** (todos sabotados de propósito antes de valer):
- Sandbox (rodando **como `chat_readonly`** no lab, nunca como superuser):
  `public.ad_metrics` → permission denied; **`public.fetch_manager_rankings_core_v2('<uuid
  alheio>')` → permission denied**; `; drop` → erro de sintaxe; `with d as (delete …)`
  na subquery → erro; `set_config('role','service_role')` → permission denied;
  `set_config('app.chat_scope_token', <outro>)` → 0 linhas;
  `set_config('statement_timeout','0',true)` + `pg_sleep(20)` → ainda cancela em 10 s;
  `set_config('work_mem','1GB',true)` + ordenação grande → cancela em 10 s sem
  derrubar o banco; 501 linhas → `truncado`; `select * from chat.query_scopes` →
  permission denied;
  `select query from pg_stat_activity where usename <> current_user` → vazio;
  `select * from pg_auth_members where member = 'chat_readonly'::regrole` → 0 linhas.
- **App continua funcionando após os REVOKEs de PUBLIC** (suíte existente no lab com
  `anon`/`authenticated`/`service_role`) — é o teste que protege o Manager, não o chat.
- **Diferencial views × RPC** no `hookify_lab`, cobrindo **todas** as métricas do
  dicionário: por anúncio e **total geral com packs sobrepostos** (dedup) e com pack
  compartilhado (silo do dono), via `chat.ad_daily` = `fetch_manager_performance_base_v145`;
  MQL = histograma da RPC + o mesmo corte. Divergiu → a view está errada.
- Gate de performance: consulta típica < 2 s, frio e quente.
- Dicionário: conjunto de chaves = `MetricKey` de `definitions.ts` (menos `score`).
- Loop com cliente falso da Anthropic: teto, cancelamento, 3 falhas, `failed` gravado.
- Acesso: compartilhado → dado do dono; revogação → some na mensagem seguinte.
- Lease: duas mensagens simultâneas do mesmo usuário → uma recebe 409; worker morto
  → lease expira em 3 min e a leitura marca `failed`; "parar" de outra aba interrompe
  entre voltas; cancelamento no meio de uma consulta → cleanup blindado grava
  `cancelled` e apaga o escopo.
- Freios: cota diária → 429 sem chamar a API; `CHAT_ENABLED=false` → 503 sem chamar;
  orçamento de entrada → `failed` com motivo.

### 6.8 Limites declarados (env vars; padrões da fase interna)

| Limite | Padrão | Onde |
|---|---|---|
| Mensagens em execução por usuário | 1 | `chat_user_leases` |
| Mensagens por usuário por dia | 40 | `CHAT_DAILY_MESSAGE_QUOTA`, lido de `chat_messages` |
| `max_tokens` da resposta | 4.000 | `CHAT_MAX_OUTPUT_TOKENS` |
| Entrada acumulada por mensagem | 400k tokens (~US$2) | `CHAT_MAX_INPUT_TOKENS_PER_MESSAGE` |
| Voltas / tempo / falhas | 15 / 3 min / 3 | `CHAT_MAX_TURNS`, `CHAT_MAX_SECONDS` |
| Kill switch | `CHAT_ENABLED` | 503 antes de qualquer chamada |
| Rate limit de rota | regra em `rate_limit._RULES` para `POST /chat/*/messages` (vale ~4× por ser em memória) | backend |
| Gasto mensal | US$300 no console da Anthropic (freio externo) | fora do código |
| Pool do sandbox | 1 conexão por worker (4), `min_size=0`, `statement_cache_size=0`; teto real = `default_pool_size` do papel no Supavisor | `CHAT_DATABASE_URL` (pooler, transaction mode, usuário `chat_readonly.<ref>`) |
| `work_mem` do papel | 32 MB (× 4 conexões = 128 MB num banco de 1 GB) | `ALTER ROLE` |
| Modelo / preço assumido | Opus atual; US$5/M entrada, US$25/M saída (a confirmar antes do passo 3) | `CHAT_MODEL` |

**Medido em produção (2026-09-08 11:39 BRT, 1 amostra fora do pico de refresh; repetir
no pico — passo 0 do plano)**: `max_connections = 60` (3 reservadas), `shared_buffers`
256 MB, `work_mem` 3,5 MB (perfil Micro). **19 conexões abertas** — 6 do PostgREST
(`authenticator`, ociosas), 1 do pooler, ~8 internas do Supabase (pg_cron, pg_net,
storage, exporter), 5 sem nome. Sobram ~38 pro pool do chat + picos do PostgREST (que
já chega a 32 no `db_slot`). Timeouts por papel: `anon` 3 s, `authenticated` 30 s,
`authenticator` **8 s** (é o que o `service_role` herda — a assimetria da memória
`supabase_role_statement_timeout_asymmetry`), `postgres` 120 s. Confirmado ao vivo:
**12 funções SECURITY DEFINER executáveis por PUBLIC** e `PUBLIC` com USAGE em
`public`. Ainda a ler no dashboard: `default_pool_size` do Supavisor.

**Custo estimado** (revisão de restrições): leve ~US$0,10; típica US$0,7–1,1; pesada
~US$5 por mensagem. Fase interna (30 msg/dia) ≈ R$500–5.000/mês. **Como produto,
100 usuários × 10 msg/dia ≈ R$80 mil/mês (~R$800/usuário) — não fecha com um tier
de R$97.** Fica registrado como fato de produto, não decidido aqui; alavancas
conhecidas (fase 2): cache incremental já incluso, Sonnet nas perguntas simples,
cota por tier, ferramentas prontas para as perguntas frequentes.

**Privacidade — o que sai por mensagem para a Anthropic**: nomes de pack, campanha,
adset e anúncio; **id da conta de anúncio Meta**; copy/headline; **transcrições**
(podem conter nomes, telefones, URLs ditos no vídeo); métricas agregadas; leads/MQL
agregados. Tipicamente 50–150 KB, pior caso ~600 KB. Não saem: e-mail, tokens,
`user_id`. Retenção default da API: 30 dias (trust & safety); ZDR é contrato à parte —
decidir antes de virar produto.

**Segredos**: `CHAT_DATABASE_URL` e `ANTHROPIC_API_KEY` só em `backend/.env` via
`env_file` — **nunca** `- VAR=${VAR}` no `environment:` do compose (memória
`compose_environment_overrides_envfile`). DSN nunca em log. `ENV_TEMPLATE.md`
atualizado.

## 7. Ordem de implementação sugerida

1. Migration A (privilégios): `REVOKE USAGE ON SCHEMA public FROM PUBLIC`,
   `REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC` + default
   privileges, mantendo os grants explícitos a `anon/authenticated/service_role`.
   **Só no lab primeiro**, com a suíte existente rodando — é o passo que pode quebrar
   o app, e vale por si (no dump pós-146: 28 funções SECURITY DEFINER em `public`,
   16 revogadas de PUBLIC, **12 abertas** — entre elas `fetch_manager_performance_base_v145`,
   `fetch_entity_performance_v145`, `fetch_manager_rankings_core_v2` e
   `ad_performance_rollup_rebuild`; eram 26 antes da 145 apagar 17 versões mortas).
2. Migration B: schema `chat`, papel de login `chat_readonly` **sem senha** (bloco
   `DO` idempotente; senha via `psql -v` fora do git), `chat.query_scopes`,
   `chat.scope()` (`search_path = ''`), `public.chat_open_scope()` /
   `public.chat_close_scope()`, views,
   `chat.sweep_query_scopes()` no pg_cron, `chat_conversations`, `chat_messages`,
   `chat_user_leases`. Pool `asyncpg` no backend. Testes de sabotagem **como
   `chat_readonly`** + diferencial completo + gate de performance no lab.
3. `metrics_dictionary.md` à mão + teste de chaves.
4. `LLMClient` + `agent_loop` + 3 ferramentas + freios, com cliente falso nos testes.
5. Rotas `chat.py` (202 + polling + cancel) + regra de rate limit.
6. Drawer.
7. Uso real interno; **medir**: `pg_stat_activity` em pico, custo real por mensagem
   (`usage`), taxa de cache; ajustar tetos, prompt e exemplos com as perguntas que
   aparecerem.

---

## 8. Revisão multi-agente

### 8.1 Cético (rodada 1) — 15 objeções, todas aceitas ao menos em parte

| # | Objeção | Sev. | Resolução |
|---|---|---|---|
| 1 | `SET ROLE` dentro de SECURITY DEFINER é proibido pelo Postgres | BLOQ. | Executor sai do PostgREST: conexão direta como papel de login (dec. 16 revisada) |
| 2 | `set_config('role','service_role')` + `query_to_xml` escapa (authenticator é membro) | BLOQ. | Papel de login sem membership → permission denied; `pg_proc` legível aceito como BAIXO |
| 3 | Temp table vaza escopo no pool do PostgREST; bloat de catálogo | ALTA | Escopo por token em `chat.query_scopes` + `chat.scope()`; sem temp table |
| 4 | `statement_timeout` setado dentro da função não vale; `limit` não limita custo | ALTA | Timeout como statement anterior + no papel + cancel do asyncpg; custo = timeout × pool |
| 5 | Grão pack×anúncio×dia duplica gasto em packs sobrepostos e cross-silo | ALTA | Grão anúncio×dia com a dedup do CTE `keys`; `packs text[]`; diferencial do total. (Pós-145 a sobreposição do mesmo dono é bloqueada no topbar; o dedup vira sentinela) |
| 6 | MQL: RPC devolve null, corte único pode ser NULL, média de médias | ALTA | Corte único por mensagem no token; `mql` NULL; `leadscore_soma` (dec. 22) |
| 7 | Duas abas → dois loops → histórico intercalado | ALTA | Lease `busy_until` + `cancel_requested_at` (dec. 21 revisada) |
| 8 | Cliente síncrono dentro do SSE bloqueia o worker | ALTA | Caminho 100% async (dec. 25) |
| 9 | `conversion_keys`, prefixo `conversion:`, 0/0 = 0 na RPC | MÉDIA | Evento resolvido pelo backend; `resultados` na view pelo `conv_key_id` do token; 0/0 = NULL (dec. 23) |
| 10 | View custa 3–10× a RPC sem as muletas dela | MÉDIA | `conversoes jsonb` fora de `ad_daily`; lateral estreita; `work_mem`; gate < 2 s |
| 11 | `sqlFormula` string não descreve ponderadas/score/reach; teste só prova cópia | MÉDIA | Numeradores aditivos → soma/soma; `score` fora; `reach` não-aditivo; diferencial completo |
| 12 | Transcrição/mídia são por `ad_name`, cross-silo | MÉDIA | `chat.ads` e `get_transcripts` resolvem por nome com a regra da RPC |
| 13 | Cerca congelada cega para ontem; packs com datas distintas | MÉDIA | Cerca derivada por mensagem; `chat.packs` mostra datas por pack (dec. 24) |
| 14 | Injeção via copy de pack compartilhado exfiltra por markdown | MÉDIA | Renderer de markdown novo com sanitização por allowlist; resultados emoldurados como dados (dec. 26) |
| 15 | Cache não medido; ordem do prefixo; pipeline do dicionário over-built | BAIXA | Ordem corrigida; custo a medir; gerador diferido — dicionário à mão + teste de chaves (dec. 30) |

Rejeitadas: nenhuma.

### 8.2 Guardião de restrições (rodada 1) — ACEITÁVEL COM CONDIÇÕES; todas as condições aceitas

| # | Restrição | Veredito | Resolução |
|---|---|---|---|
| 1 | Conexões: 16 novas num Micro de 60 que já caiu; Supavisor exige `statement_cache_size=0` | FAIL | Pool 1/worker, `min_size=0`, cache de prepared off; medir antes de subir (dec. 28) |
| 2 | SSE: Cloudflare 100 s, Traefik fora do repo, GZip, fetch sem refresh, erro mid-stream, deploy corta em 50 s | condições | **Job + polling** no lugar de SSE (dec. 14 revisada); deploy → órfã vira `failed` na leitura |
| 3 | Privacidade: id da conta Meta e transcrições saem; retenção 30 d; RPCs alcançáveis | PASS/FAIL | Declarado em 6.8; RPCs fechadas pela dec. 27 |
| 4 | Custo: sem freio real; ~US$0,7–1,1 típica; produto não fecha com tier de R$97 | FAIL | Freios da dec. 29; padrões em 6.8 (aceitos pelo idealizador); custo de produto registrado (dec. 32) |
| 5 | Lease renovado de task cancelável; cleanup cancelado junto; escopos órfãos; sem linha para `failed` | FAIL/UNCLEAR | Sem renovação; cleanup blindado; sweep no pg_cron; `pending` no claim (dec. 21) |
| 6 | PUBLIC tem USAGE em `public` e EXECUTE em 26 SECURITY DEFINER; `work_mem` USERSET; escrita em `chat` via PostgREST; RLS de `chat_messages` | FAIL | REVOKEs de PUBLIC em migration própria testada no lab (dec. 27); `work_mem` residual MÉDIO aceito; `chat_open_scope()` RPC; `user_id` desnormalizado |
| 7 | Manutenibilidade: gerador, renovação, SSE, `manager_ranking`, renomear/arquivar deferíveis | condições | Todos diferidos (dec. 18, 30; 6.4, 6.6) |
| 8 | Papel LOGIN com senha em migration versionada; testes como superuser não provam nada | condições | Sem senha no arquivo; testes como `chat_readonly` (dec. 31) |

Limites pedidos pelo guardião: declarados em 6.8. Ficam **a medir no passo 7**:
`pg_stat_activity` em pico, `default_pool_size` do Supavisor, preço/modelo exato.

### 8.3 Advogado do usuário (rodada 1) — CLARA COM AJUSTES; 12 achados, todos aceitos

| # | Achado | Sev. | Resolução |
|---|---|---|---|
| 1 | Setup congelado × topbar vivo; evento contraditório; abrir conversa não muda o topbar | ALTA | Cabeçalho fixo; regra explícita; evento aplica-se à conversa (dec. 33) |
| 2 | "Foco/cerca" invisíveis; resposta fora do período sem aviso; cerca cresce com auto_refresh | ALTA | Termos fora da UI; resposta abre declarando o período; cabeçalho mostra "histórico desde" (dec. 35) |
| 3 | 30–90 s sem estado inicial, contador ou anti-duplo-envio | ALTA | "Lendo sua pergunta…", contador, lista crescente, campo desabilitado (dec. 38) |
| 4 | Estados em vocabulário interno; parcial entregue como completa | ALTA | Tabela de estados em 6.6; status `partial` (dec. 34) |
| 5 | Vocabulário diverge da tela; linha "a tela mostra 0" era falsa | ALTA | Paridade: "sem dado", "indisponível" + frase do topbar, dedup, reach (dec. 23 corrigida, 35) |
| 6 | Mobile em branco | ALTA | Desktop-only declarado; leitura no mobile no backlog (dec. 37) |
| 7 | Domínio indefinido; headlines na fronteira | MÉDIA | Domínio inclui copy a partir dos dados (dec. 36) |
| 8 | 409 e cota sem onde/quando | MÉDIA | Link para a conversa ocupada; reset à meia-noite de Brasília; aviso aos 35 (dec. 38) |
| 9 | SQL é ruído no colapsado | MÉDIA | `purpose` + linhas + tempo; SQL atrás de "ver consulta" |
| 10 | Ícone e vazio mudos | MÉDIA | Tooltip; 3 linhas no vazio; "Nova conversa" |
| 11 | Próxima ação do MQL quebra para viewer; revogação soa como bug | MÉDIA | Copy por papel; "O dono removeu seu acesso"; histórico permanece legível |
| 12 | Store do drawer sem escopo por usuário | BAIXA | Store não persistido (dec. 37) |

### 8.4 Árbitro — REVISE → APROVADO após 14 edições de texto

Disposição das 35 objeções: 30 aceitas-resolvidas, 5 aceitas-incompletas (só texto:
sobras de rodadas anteriores e o renderer de `/docs`, que não existe), 0 rejeitadas.
Todas as 11 edições obrigatórias e as 3 opcionais foram aplicadas nesta versão.

Riscos residuais aceitos para a v1 interna, com reavaliação obrigatória antes de
virar produto: **custo por usuário** (dec. 32), **privacidade/ZDR** (§6.8),
**`work_mem` USERSET** (§6.2). Aceitos sem reavaliação: `pg_proc` legível, rate limit
em memória (dívida geral do projeto), serialização de 1 conexão por worker (medir no
passo 7), economia real do cache (medir). Sugestão do árbitro fora da v1: devolver a
cota em `failed` por falha nossa (worker/deploy) quando virar produto.

Critérios de saída: Understanding Lock confirmado; abordagem A aceita (revisada para
job + polling); assunções em §2; riscos em §6.2/§6.8; log de decisões completo
(38 entradas, 4 revisadas, 1 superada). **Disposição final: APROVADO.**

