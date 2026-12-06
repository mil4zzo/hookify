# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Hookify** is a Meta Ads management platform. It connects to the Facebook Graph API (v24.0) to pull ad data into a Supabase (PostgreSQL) database, and exposes it through a FastAPI backend consumed by a Next.js 15 frontend.

---

## Development Commands

### Backend (FastAPI — Python)

```bash
cd backend
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app/main.py                 # runs on http://localhost:8000
```

Run tests:
```bash
pytest tests/
pytest tests/test_specific.py     # single test file
```

### Frontend (Next.js 15)

```bash
cd frontend
npm install
npm run dev                        # runs on http://localhost:3000
npm run build
npm run lint
npm run generate:themes            # regenerate Tailwind theme CSS
```

### Docker Deployment (VPS)

```bash
cd deploy
./deploy.sh            # deploy with cache
./deploy.sh --no-cache # full rebuild
docker compose logs -f backend
./cleanup.sh           # free disk space (unused images, volumes, build cache)
```

---

## Architecture

### Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 15 (App Router), React 18, TypeScript, Tailwind CSS, shadcn/ui |
| State | Zustand (client state), TanStack Query (server state/caching) |
| Backend | FastAPI + Uvicorn |
| Database | Supabase (PostgreSQL + Auth + RLS) |
| Integrations | Meta Graph API v24.0, Google OAuth + Sheets, AssemblyAI |
| Infra | Docker + Traefik (SSL) on Hostinger VPS |

### Request Flow

```
Frontend (Next.js) → Axios → FastAPI backend → Meta Graph API / Supabase
```

Authentication is handled by Supabase Auth. The frontend stores the JWT from Supabase and passes it in the `Authorization` header to the backend. The backend validates the JWT against `SUPABASE_JWKS_URL`.

The backend never exposes `SUPABASE_SERVICE_ROLE_KEY` to the client — it's used only server-side for privileged queries.

### Key Backend Patterns

**Async Job Tracking**: Long-running Meta API operations (bulk ad/campaign creation) use a two-phase pattern:
1. Submit job → returns `job_id`
2. Client polls `/facebook/jobs/{job_id}` until completion

In-memory `JobTracker` service manages job state during the lifecycle of the request.

**Supabase Client**: Two clients exist — one authenticated as service role (`supabase_client.py`) for backend operations, one using the user JWT for RLS-enforced queries.

**Feature Flags via env vars**: Several behaviors are toggled in `.env`, including:
- `ANALYTICS_MANAGER_RPC_ENABLED` / `ANALYTICS_MANAGER_RPC_FAIL_OPEN` — controls whether analytics uses a Supabase RPC or falls back
- `LOG_SUPPRESS_HTTPX`, `LOG_META_USAGE`, `LOG_AD_ID_TRUNCATED` — logging verbosity

### Key Frontend Patterns

**API client**: Configured in `frontend/lib/api/`. Base URL from `NEXT_PUBLIC_API_BASE_URL`. Auth token is injected via Axios interceptor using the Supabase session.

**Route layout**: Uses Next.js App Router. `(auth)/` wraps authenticated pages. `callback/` handles OAuth redirects (Facebook and Google). Most feature pages live under `/manager`, `/explorer`, `/insights`, `/rankings`, `/upload`.

**UI components**: shadcn/ui (Radix primitives) in `components/ui/`. Project-specific components are in `components/ads/`, `components/manager/`, etc. Do not add raw Radix usage — go through shadcn wrappers.

**Design system (OBRIGATÓRIO ao criar/editar UI)**: antes de criar qualquer componente visual, leia `documentation/authenticated-app-visual-standard.md`. Regras inegociáveis, todas medidas — não improvise variação:

- **Superfície sai da escada de cinco níveis** (`background` 0 · `card`/`muted`/`popover` 1 · `surface-2` 2 · `input`/`surface-3` 3 · `border` 4). Regra mecânica: **onde se age, sobe um nível; onde se lê, desce um**; vizinhos nunca no mesmo nível sem borda. Desempate quando há leitura e ação: rolagem ou volume de conteúdo desce, linha que é um formulário sobe. NUNCA pinte superfície com a escala `-N` (nem em parada de gradiente): ela mistura com a página e inverte de sinal entre os temas.
- **A escala `-N` é só tinta** (`bg-primary-10`, `border-warning-30`) e é alpha real. **Preenchimento sólido de botão usa o passo escuro** da cor (`success-800`, `destructive-600`), porque o tom de texto reprova no contraste com branco.
- **Física da interface:** `btn-lit` = clicável (luz de cima), `btn-tonal` = secundário, `state-pressed` = **já acionado** (luz invertida: aba ativa, item do menu da página atual, dia do calendário, opção escolhida) e `control-lit` / `<Button variant="picker">` = **gatilho** (abre lista para escolher ou filtrar: borda do campo + degradê, sem sombra). Botão executa ação e tem sombra; gatilho guarda valor e não tem. Campo de texto é chapado.
- **Foco é sempre desenhado POR DENTRO**: campo usa a própria borda (`focus:border-primary`); o resto usa a classe `focus-inset`. Anel externo (`focus:ring-2`, `ring-offset-*`) é proibido — qualquer container com rolagem corta os 4px.
- **Altura de controle: 40px, uma só**, sempre via prop `size` (`sm` é a mesma altura com menos respiro lateral), NUNCA via `h-8`/`h-9`/`h-10` em className. Exceções: chip de uma palavra (24px) e aba (32px). Grupo horizontal de botões: `gap-3`.
- **Tipografia:** dois tons de texto (`foreground`, `muted-foreground`; apagado = `opacity-50`). `text-2xs` (10px) só em rótulo em maiúsculas, selo e dado em célula densa — **frase é `text-xs`**. Nunca `text-[Npx]`. Raio por papel: `rounded-sm` pastilha, `rounded-md` controle e bloco, `rounded-lg` cartão e modal, `rounded-full` pílula. Borda: um token (`border-border`). Sombras: só `shadow-elevation-flat/raised/overlay`. Camadas: só `z-sticky/overlay/modal/dropdown/toast/tooltip`.
- **Área que rola é sempre `ScrollRegion`** (`components/common/ScrollRegion`): véu de corte e esconder-barra são props separadas (`fade`, `scrollbar`), o véu é máscara (funciona sobre qualquer superfície) e só aparece na borda que corta conteúdo. `scrollbar="gutter"` quando houver vizinho que não rola, senão o conteúdo sai do eixo por meia barra. O checker barra o feito à mão.
- **Estado vazio é sempre `StatePanel`** (empilhado, nunca card elevado). Moldura pelo lugar: `frame="dashed"` no lugar de lista/grade no corpo da página, `none` dentro de card/modal/tabela, `layout="inline"` em linha de tabela; erro nunca tracejado (`frame="tint"` quando substitui conteúdo sem fundo próprio). Tracejado tem dois donos: estado vazio (apagado) e área que recebe arrasto (borda padrão, `primary` no arrasto).
- **Tailwind 3.4, não 4.** Quatro jeitos de uma classe não gerar CSS e sumir calada: barra de opacidade em token do tema (`bg-destructive/5`), sintaxe v4 (`aria-invalid:`, `rounded-xs`), passo fora da escala e `var()` inexistente. Ao colar componente do shadcn, converta antes.
- O `cn()` usa `extendTailwindMerge` com os tokens custom registrados (`lib/utils/cn.ts`). Novo token no tailwind.config → registrar também lá (spacing em `SPACING_TOKENS`; shadow/z/fontSize em `classGroups`).
- `npm run check:design-system` + `tsc --noEmit` rodam no pre-commit (husky). O checker cobre o que é mecânico; nível certo de superfície e papel do texto são julgamento seu. Exceção pontual: `// design-system-exception: rule-id - razão` na linha acima da violação.

**Notifications**: toast é sempre pelos helpers de `lib/utils/toast.tsx` (`showSuccess`/`showError`/`showWarning`/`showInfo`/`showLoading`, com `id`, `description`, `durationMs`) — card colorido com X. `toast` cru do `sonner` sai cinza e sem X; o checker barra (`raw-sonner-toast`). Erro que já aparece no lugar do conteúdo não ganha toast junto.

---

## Environment Variables

### Backend (`backend/.env`)

```
FACEBOOK_CLIENT_ID, FACEBOOK_CLIENT_SECRET
SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY
SUPABASE_JWKS_URL
ENCRYPTION_KEY                    # base64-encoded, used to encrypt stored tokens
CORS_ORIGINS                      # comma-separated allowed origins
ASSEMBLYAI_API_KEY
GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET
LOG_LEVEL, LOG_SUPPRESS_HTTPX, LOG_META_USAGE, LOG_AD_ID_TRUNCATED
ANALYTICS_MANAGER_RPC_ENABLED, ANALYTICS_MANAGER_RPC_FAIL_OPEN
```

### Frontend (`frontend/.env.local`)

```
NEXT_PUBLIC_API_BASE_URL          # backend URL (http://localhost:8000 dev)
NEXT_PUBLIC_FB_REDIRECT_URI       # Facebook OAuth redirect
NEXT_PUBLIC_SUPABASE_URL
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_DEFAULT_KEY
NEXT_PUBLIC_SENTRY_DSN
```

---

## Database

Supabase PostgreSQL with Row-Level Security (RLS). Migrations live in `supabase/migrations/`. The full schema is in `supabase/schema.sql`.

**RPC de leitura: toda leitura recortada pela seleção.** Nenhuma CTE/subconsulta lê tabela
base filtrando só por usuário — recorte por pack, período ou pelas chaves das linhas que vão
sair, com índice que traga as colunas lidas (`INCLUDE`). Meça cada CTE frio, em páginas
(`EXPLAIN (ANALYZE, BUFFERS)`), não em ms quente: produção tem 256 MB de cache e o
`service_role` corta em 8 s. Caso real: migration 208 (20 s → 21 ms).

### Arquivos de referência do schema

| Arquivo | Quando usar |
|---|---|
| `supabase/schema_map.md` | Consulta rápida de tabelas e colunas — leia este primeiro |
| `supabase/schema.sql` | Detalhes de constraints, índices, RLS policies, funções/RPCs, triggers |
| `supabase/migrations/` | Histórico de alterações — não consultar para entender o schema atual |

**Fluxo de leitura:** sempre comece pelo `schema_map.md`. Só vá ao `schema.sql` se precisar de algo além de nomes de colunas e tipos (ex: corpo de uma função RPC, política RLS específica, índice).

**Não é necessário consultar os arquivos de `migrations/`** para entender o schema — eles servem apenas para rastrear histórico de alterações.

### Sincronizar schema com o banco remoto

Quando o banco remoto evoluir (nova migration aplicada), sincronize os arquivos locais:

```bash
# 1. Atualizar schema.sql
pg_dump "postgresql://postgres:SENHA@db.yyhiwayyvawsdsptdklx.supabase.co:5432/postgres" \
  --schema-only --schema=public -f supabase/schema.sql

# 2. Regenerar schema_map.md
py supabase/generate_schema_map.py
```

Tabelas: `ad_accounts`, `ad_media_library`, `ad_metric_pack_map`, `ad_metrics`, `ad_sheet_integrations`, `ad_transcriptions`, `ads`, `campaign_launch_items`, `facebook_connections`, `google_accounts`, `jobs`, `packs`, `user_preferences`.

All schema changes must go through migration files — never edit `schema.sql` directly without a corresponding migration.

**Numeração de migration (sessões em paralelo):** o próximo número é o maior encontrado
em **todos os branches e worktrees**, não só no atual — duas sessões olhando o próprio
branch chegam ao mesmo "próximo" e colidem (aconteceu em 2026-09-09: a marca de
renomeação da planilha e o sandbox do chat pegaram 147/148 juntas).

```bash
git for-each-ref --format='%(refname:short)' refs/heads refs/remotes |
  while read -r r; do git ls-tree -r --name-only "$r" -- supabase/migrations/; done |
  sed -n 's|.*/\([0-9][0-9][0-9]\)_.*|\1|p' | sort -u | tail -1
```

O pre-commit roda `supabase/check_migration_numbers.sh` e recusa o commit quando o
número já pertence a outra migration (em qualquer branch ou no próprio commit).
`NNN_rollback.sql` e `NNN_x.template.sql` acompanham a migration `NNN` e não contam
como número novo. Limite: ele lê os branches locais e os remotos **já buscados** — dê um
`git fetch` antes de numerar quando houver trabalho em outra máquina.

**Worktree novo:** `frontend/.husky/_` e `frontend/node_modules` são gerados pelo
`npm install` e não vão para o git — sem eles o git não acha hook nenhum e os checks
passam batido. Ao criar um worktree, copie `frontend/.husky/_` de outro worktree (ou
rode `npm install` em `frontend/`, necessário de qualquer forma para mexer no frontend).
Atalho sem duplicar 1 GB: junction para o `node_modules` do worktree principal —
`cmd /c "mklink /J C:\projetos\<worktree>\frontend\node_modules C:\projetos\Hookify\frontend\node_modules"`
(as versões são as mesmas enquanto o `package-lock.json` for o mesmo). O mesmo vale para
`backend/.env`: copie de outro worktree — parte da suíte do backend lê `SUPABASE_URL` do
ambiente e falha sem ele.

---

## Documentation

Internal docs in `/documentation/`:
- `authenticated-app-visual-standard.md` — UI/UX visual standards to follow
- `como-funciona-o-app.md` — feature explanations in Portuguese
- `explorer-page-design.md`, `pagina-insights.md` — page-level specs
- `decisoes-tecnicas.md` — decisões de arquitetura e lições aprendidas (espelho humano da memória do Claude)

Deployment docs in `/deploy/`: `README.md`, `QUICK_START.md`, `ENV_TEMPLATE.md`, `SETUP_GUIDE.md`, `TEST_CHECKLIST.md`.

## Filosofia de trabalho

Registrada em 2026-08-27, depois da semana em que o Manager foi de ~20 s para ~1 s.
O ganho não veio de uma técnica (o rollup foi só o último passo) — veio de uma postura,
que é a do projeto:

- **Questionar o porquê antes de aceitar o sintoma.** "O banco não aguenta" é hipótese,
  não diagnóstico. A pergunta certa era "por que 77 linhas custam 470 MB de temporário?".
- **Medir antes de concluir — e desconfiar da própria medição** (frio × quente, isolado ×
  concorrente, janela com incidente mede a fila, burst esgotado pelo próprio teste).
- **Caçar desperdício antes de otimizar.** Diante de lentidão ou custo, a primeira
  pergunta é "o que está sendo feito que não precisava?" — chamadas sem consumidor,
  dados que ninguém lê, período inteiro lido para usar 5 dias, escrita do que não mudou.
  Só depois: "como fazer mais rápido o que precisa".
- **Revisar com detalhe.** Todo mecanismo novo com teste que já foi sabotado de propósito
  (um teste que nunca falhou não provou nada); toda troca de cálculo com diferencial
  contra a versão anterior antes do cutover.
- **Eficiência é filosofia do produto, não tarefa.** "O banco só é tocado quando o dado
  mudou" é um mecanismo (carimbo de frescor na chave do cache + persistência), não uma
  intenção.

### Como explicar as coisas

Quem escreve ~99% do código é o Claude; quem decide o produto é o idealizador, que não
tem base técnica profunda e é forte exatamente onde o Claude não é: pensar de forma
prática, analisar fluxos e lógicas, pensar produto, comparar com o mundo real. Para ele
decidir com cabeça de produto, toda explicação técnica traz a camada prática — o que o
problema significa na vida real, o que acontece se não arrumar, o que se ganha ao
arrumar, prós/contras/efeitos colaterais (inclusive o que passa a custar), em unidades
que se sentem (segundos na tela, MB, R$). Termos técnicos são bem-vindos, com uma
tradução curta quando novos. **Nome criado pelo Claude** (`ad_performance_daily`,
"carimbo de frescor", `_base_v130`) nunca aparece como se já fosse conhecido: na primeira
menção, o que é e para que serve. Isto é um refino do que já funciona, não um checklist.

## Gerenciamento de memória e decisões técnicas

O default é **NÃO registrar**. A memória existe para carregar, em toda sessão
futura, apenas o que mudaria uma decisão — não para arquivar o que foi feito
(isso é o git). Cada memória tem custo permanente: ocupa contexto e leitura em
todas as conversas seguintes. Registre com parcimônia.

### Teste antes de registrar (todos precisam ser "sim")

1. **Mudaria uma decisão futura?** Sem esta nota, eu (ou outro Claude)
   repetiria um erro ou tomaria uma decisão pior numa próxima tarefa?
2. **É não-derivável?** A informação NÃO pode ser recuperada lendo o código,
   o schema, o histórico git ou o próprio `CLAUDE.md`?
3. **É durável?** Continua verdadeira depois que a tarefa atual fechar (não é
   estado de trabalho em andamento)?

Na dúvida em qualquer um dos três → **não registre**. É melhor perder uma nota
marginal do que inflar o contexto de todas as sessões futuras.

### Casos que tipicamente passam no teste

- Comportamento inesperado/contra-intuitivo de API externa (Meta, Supabase) que
  já custou um bug e voltaria a custar.
- Restrição de negócio/técnica que o código não revela e que limita escolhas
  futuras.
- Decisão de arquitetura cuja motivação foi rejeitada em favor de outra — o
  "por que NÃO fizemos X" que se perde no git.

### Casos que NÃO registrar

- Qualquer coisa derivável lendo código, schema ou git (estrutura, o fix em si).
- Padrão de código "boa prática" genérico sem sutileza específica do projeto.
- Detalhe de tarefa em andamento (use tasks).
- O que já está no `CLAUDE.md`.
- Uma sutileza a mais sobre um tema que já tem memória → **atualize a existente,
  não crie um arquivo novo**.

### Consolidação (preferir sobre criação)

Antes de criar, procure memória existente que cubra o mesmo tema e **edite-a**.
Se duas memórias tratam do mesmo assunto, funda-as. Uma memória que se provou
errada deve ser **removida**, não deixada como ruído. O objetivo é um conjunto
pequeno e afiado, não um log que só cresce.

### Como registrar (quando passar no teste)

Atualizar **ambos**:

1. `C:\Users\worki\.claude\projects\C--projetos-Hookify\memory\` — arquivo
   individual + índice `MEMORY.md`.
2. `/documentation/decisoes-tecnicas.md` — espelho humano, versionado em git.

### Notificação

Ao criar, atualizar ou remover uma memória, informar ao final da mensagem: o que
foi feito e qual arquivo. (Não notificar quando decidir **não** registrar — isso
é o comportamento normal, não um evento.)
