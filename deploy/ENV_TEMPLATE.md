# Template de Variáveis de Ambiente

## Backend - backend/.env

Crie o arquivo `backend/.env` com o seguinte conteúdo:

```bash
FACEBOOK_CLIENT_ID=seu_client_id_aqui
FACEBOOK_CLIENT_SECRET=seu_client_secret_aqui
FACEBOOK_AUTH_BASE_URL=https://www.facebook.com/v24.0/dialog/oauth
FACEBOOK_TOKEN_URL=https://graph.facebook.com/v24.0/oauth/access_token

SUPABASE_URL=https://seu-projeto.supabase.co
SUPABASE_KEY=sua_anon_key_aqui
SUPABASE_ANON_KEY=sua_anon_key_aqui
SUPABASE_SERVICE_ROLE_KEY=sua_service_role_key_aqui
SUPABASE_JWKS_URL=https://seu-projeto.supabase.co/auth/v1/.well-known/jwks.json

CORS_ORIGINS=https://hookifyads.com,https://www.hookifyads.com
LOG_LEVEL=info
ENCRYPTION_KEY=sua_chave_de_criptografia_aqui

# Teto de concorrência de banco (ver backend/app/core/db_concurrency.py).
# O Postgres aceita 60 conexões (3 p/ superuser, ~10 fixas do Auth) => ~45 para
# a aplicação. O backend roda `uvicorn --workers 4`, então o teto REAL é
# DB_MAX_CONCURRENT_CALLS x 4. Default 8 => 32 no total, com folga.
# ATENÇÃO: subir isto sem subir max_connections do Postgres reabre o
# esgotamento de pool (53300) que derrubou o banco em 2026-08-24.
# DB_MAX_CONCURRENT_CALLS=8
# DB_SLOT_ACQUIRE_TIMEOUT_S=20
# Sub-cota de background dentro do teto acima. Trabalho de background e muito
# mais paralelo que tela (transcricao 20 threads, miniaturas ate 16). A diferenca
# DB_MAX - DB_BACKGROUND_MAX fica sempre reservada para requisicao interativa.
# DB_BACKGROUND_MAX_CONCURRENT_CALLS=5
# Rede de segurança: threadpool de rotas síncronas por worker (padrão Starlette
# é 40; com 4 workers seriam 160 operações bloqueantes simultâneas).
# BACKEND_THREADPOOL_LIMIT=24

# Abortar trabalho quando o navegador ja desligou (ver app/core/client_disconnect.py).
# Rota sincrona nao pode ser interrompida pelo framework; a checagem e cooperativa,
# em pontos seguros ANTES de trabalho somente-leitura. Kill switch: "false" volta ao
# comportamento antigo (terminar tudo sempre, mesmo sem ninguem para ler).
# CLIENT_DISCONNECT_ABORT_ENABLED=true

# AssemblyAI (transcrição de vídeos)
ASSEMBLYAI_API_KEY=sua_chave_assemblyai_aqui

# Chat Analista (documentation/chat-analista-design.md, seção 6.8). Desligado por
# padrão: toda rota do chat responde 503 até CHAT_ENABLED=true.
# CHAT_ENABLED=false
# Conexão DIRETA do sandbox de SQL como o papel de login chat_readonly (migration
# 150), pelo pooler do Supabase em transaction mode (usuário chat_readonly.<ref>,
# porta 6543). NUNCA a URL do postgres/service role: o sandbox só é seguro porque
# esse papel não é membro de nada e só enxerga o schema `chat`. A senha do papel
# é definida FORA do git: psql "$DB_URL" -v pw="$CHAT_DB_PASSWORD"
#   -c "alter role chat_readonly password :'pw'".
# CHAT_DATABASE_URL=postgresql://chat_readonly.<ref>:SENHA@aws-0-<regiao>.pooler.supabase.com:6543/postgres
#
# Provedor do modelo — as DUAS chaves ficam sempre no .env (ativas ou não): trocar
# de provedor é mudar CHAT_PROVIDER + restart do backend, nunca redeploy.
#   openai      (PADRÃO desde 21/09) Responses API, gpt-5.6-terra, ferramentas COM
#               raciocínio.
#   anthropic   Messages API (claude-opus-5).
#   openai-chat Chat Completions: só para modelo SEM raciocínio.
# CHAT_PROVIDER=openai
# CHAT_OPENAI_MODEL=gpt-5.6-terra
# OPENAI_API_KEY=sk-...
# CHAT_MODEL=claude-opus-5
# ANTHROPIC_API_KEY=sk-ant-...
#
# Seletor de modelo no drawer: quais aparecem (nesta ordem) e qual vem marcado. O
# catalogo (com os precos de cada um) esta em app/core/config.py; nome fora dele e
# ignorado com aviso no log. Sem CHAT_DEFAULT_MODEL vale o modelo das variaveis acima.
# Claude fica fora da lista padrao enquanto a organizacao nao for verificada na
# Anthropic (ela recusa toda chamada ate la).
# CHAT_MODELS=gpt-5.6-terra,gpt-5.6-luna
# CHAT_DEFAULT_MODEL=gpt-5.6-terra
# Quem escreve o TITULO da conversa (uma vez por conversa, depois da primeira
# resposta): o mais barato do catalogo, nunca o que respondeu. Nao precisa estar em
# CHAT_MODELS. Vazio = titulo tirado da primeira linha da resposta, sem custo.
# CHAT_TITLE_MODEL=gpt-5.6-luna
# CHAT_TITLE_TIMEOUT_S=20
# Esforco de raciocinio do gpt-5.6 (none|low|medium|high|xhigh|max); vazio = padrao
# da API ('medium' no terra).
# CHAT_OPENAI_REASONING_EFFORT=
# Tetos (todos opcionais; os padrões são os da fase interna):
# CHAT_SANDBOX_MAX_ROWS=500            CHAT_SANDBOX_MAX_BYTES=40000
# CHAT_SANDBOX_STATEMENT_TIMEOUT_S=10  CHAT_SANDBOX_CLIENT_TIMEOUT_S=12
# CHAT_SANDBOX_POOL_SIZE=1             CHAT_SCOPE_TTL_S=300
# CHAT_DAILY_MESSAGE_QUOTA=40          CHAT_MAX_OUTPUT_TOKENS=4000
# CHAT_MAX_INPUT_TOKENS_PER_MESSAGE=400000
# CHAT_MAX_TURNS=15                    CHAT_MAX_SECONDS=180
# CHAT_OPENAI_MAX_OUTPUT_TOKENS=16000
# Preco so para o custo ESTIMADO gravado em chat_messages.usage. Modelo do catalogo usa
# o preco DELE (Terra 2/12, Luna 0,20/1,20 — tabela da OpenAI depois do corte de
# 2026-07-30); as duas linhas abaixo valem para modelo FORA do catalogo. Os
# multiplicadores de cache valem para todos.
# CHAT_PRICE_INPUT_USD_PER_MTOK=5      CHAT_PRICE_OUTPUT_USD_PER_MTOK=25
# CHAT_PRICE_CACHE_WRITE_MULT=1.25     CHAT_PRICE_CACHE_READ_MULT=0.1
# Historico reenviado por mensagem (chars), tetos das ferramentas, fuso da cota.
# CHAT_HISTORY_MAX_CHARS=120000        CHAT_CREATIVES_MAX_ADS=20
# CHAT_TRANSCRIPTS_MAX_ADS=10          CHAT_TRANSCRIPT_MAX_CHARS=8000
# CHAT_QUOTA_TIMEZONE=America/Sao_Paulo
# CHAT_OPENAI_REASONING_EFFORT=medium   # none|low|medium|high|xhigh|max
# CHAT_OPENAI_MAX_OUTPUT_TOKENS=16000   # o raciocinio conta dentro deste teto
# Precos do gpt-5.6-terra: CHAT_PRICE_INPUT_USD_PER_MTOK=2  CHAT_PRICE_OUTPUT_USD_PER_MTOK=12

# Google OAuth (Leadscore via Google Sheets)
GOOGLE_OAUTH_CLIENT_ID=seu_google_client_id_aqui
GOOGLE_OAUTH_CLIENT_SECRET=seu_google_client_secret_aqui
# Opcional: fixar um redirect por ambiente (senão é derivado do request)
# GOOGLE_OAUTH_REDIRECT_URI=https://hookifyads.com/callback/google

# Stripe billing
STRIPE_SECRET_KEY=sk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PRICE_INSIDER_MONTHLY=price_...
STRIPE_PRICE_INSIDER_ANNUAL=price_...
# Pix no plano anual (pagamento avulso de 12 meses, sem renovação automática).
# Exige Pix habilitado no Dashboard + NEXT_PUBLIC_BILLING_PIX_ENABLED=true no frontend.
STRIPE_PIX_ENABLED=false
STRIPE_PIX_ANNUAL_AMOUNT_CENTS=79000
FRONTEND_BASE_URL=https://hookifyads.com
```

## Frontend - frontend/.env.local

Crie o arquivo `frontend/.env.local` com o seguinte conteúdo:

```bash
NEXT_PUBLIC_API_BASE_URL=https://hookifyads.com/api
NEXT_PUBLIC_FB_REDIRECT_URI=https://hookifyads.com/callback
NEXT_PUBLIC_USE_REMOTE_API=true
NEXT_PUBLIC_SUPABASE_URL=https://seu-projeto.supabase.co
NEXT_PUBLIC_SUPABASE_ANON_KEY=sua_anon_key_aqui
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_DEFAULT_KEY=sua_publishable_key_aqui
NEXT_PUBLIC_SENTRY_DSN=
# Mostrar botão "Pagar anual com Pix" — ligar junto com STRIPE_PIX_ENABLED do backend
NEXT_PUBLIC_BILLING_PIX_ENABLED=false
# SENTRY_AUTH_TOKEN é consumido como SECRET do BuildKit (não como build arg), para não
# ficar gravado nas camadas da imagem. Continua sendo lido daqui — só muda o transporte.
SENTRY_AUTH_TOKEN=
SENTRY_ORG=
SENTRY_PROJECT=
```

## Deploy - deploy/.env (necessário em produção)

`docker-compose` resolve `${VAR}` em **build args** consultando o `.env` da pasta onde o compose roda (ou variáveis exportadas no shell). Como os build args do Next (`NEXT_PUBLIC_*`, `SENTRY_*`) precisam ser resolvidos em build-time — e não podem vir do `env_file` — você **precisa** ter um `deploy/.env` no servidor com pelo menos os valores que o Next embeda no bundle:

```bash
# deploy/.env (no VPS, NÃO commitar — fica fora do git)
NEXT_PUBLIC_API_BASE_URL=https://api.hookifyads.com
NEXT_PUBLIC_FB_REDIRECT_URI=https://hookifyads.com/callback
NEXT_PUBLIC_USE_REMOTE_API=true
NEXT_PUBLIC_SUPABASE_URL=https://seu-projeto.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_DEFAULT_KEY=sua_publishable_key_aqui
NEXT_PUBLIC_SENTRY_DSN=
# Mostrar botão "Pagar anual com Pix" — ligar junto com STRIPE_PIX_ENABLED do backend
NEXT_PUBLIC_BILLING_PIX_ENABLED=false
# SENTRY_AUTH_TOKEN é consumido como SECRET do BuildKit (não como build arg), para não
# ficar gravado nas camadas da imagem. Continua sendo lido daqui — só muda o transporte.
SENTRY_AUTH_TOKEN=
SENTRY_ORG=
SENTRY_PROJECT=
```

**Atalho prático (assumindo que `frontend/.env.local` já contém os mesmos valores):**

```bash
cd /var/www/hookify/deploy
ln -sf ../frontend/.env.local .env
chmod 600 ../frontend/.env.local
```

Sem esse arquivo o build do Next sai com `NEXT_PUBLIC_SUPABASE_URL=""` embedado no bundle e o frontend não consegue autenticar (login redireciona infinitamente).

> Vars de **runtime** do backend (Supabase, Facebook, AssemblyAI, etc.) NÃO precisam estar em `deploy/.env` — elas vêm via `env_file: ../backend/.env` direto pro container.

## Como obter as credenciais

### Facebook OAuth
1. Acesse https://developers.facebook.com/
2. Vá em "Meus Apps" > Seu App
3. Em "Configurações" > "Básico", você encontra:
   - App ID (FACEBOOK_CLIENT_ID)
   - App Secret (FACEBOOK_CLIENT_SECRET)
4. Em "Produtos" > "Facebook Login" > "Configurações", adicione:
   - URL de redirecionamento válido: `https://hookifyads.com/callback`
   - Domínios de aplicativo válidos: `hookifyads.com`

### Supabase
1. Acesse seu projeto no Supabase
2. Vá em "Settings" > "API"
3. Você encontrará:
   - Project URL (SUPABASE_URL)
   - anon/public key (SUPABASE_ANON_KEY)
   - service_role key (SUPABASE_SERVICE_ROLE_KEY) - **NUNCA exponha no frontend**

### ENCRYPTION_KEY
Use uma chave segura de 32 caracteres. Você pode gerar com:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### AssemblyAI
1. Acesse https://www.assemblyai.com/app/account
2. Em "API Keys", copie a chave existente ou crie uma nova
3. Cole em `ASSEMBLYAI_API_KEY`. Sem essa chave a transcrição falha com `ASSEMBLYAI_API_KEY não configurada`.

### Stripe (billing Insider)
1. Acesse https://dashboard.stripe.com → **Products** → crie produto "Insider"
2. Adicione dois preços recorrentes:
   - Mensal: R$97,00 / mês → copie o `price_...` como `STRIPE_PRICE_INSIDER_MONTHLY`
   - Anual: R$790,00 / ano → copie o `price_...` como `STRIPE_PRICE_INSIDER_ANNUAL`
3. Para parcelamento no plano anual: **Settings → Payment methods → Card installments** → habilitar
4. **Developers → Webhooks** → Add endpoint: `https://api.hookifyads.com/billing/webhook`
   - Eventos: `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
     `customer.subscription.updated`, `customer.subscription.deleted`,
     `invoice.payment_succeeded`, `invoice.payment_failed`, `invoice.payment_action_required`
   - Copie o Signing secret como `STRIPE_WEBHOOK_SECRET`
5. **Developers → API keys** → copie a Secret key como `STRIPE_SECRET_KEY`
6. **Settings → Customer portal** → habilitar e configurar opções de cancelamento/troca
7. **Dunning (obrigatório conferir):** Settings → Billing → **Subscriptions and emails** →
   "Manage failed payments" → em *If all retries fail*, selecionar **Cancel the subscription**
   (o backend depende do evento `customer.subscription.deleted` para rebaixar o tier; o código
   tem guarda extra que não estende `expires_at` em `past_due`/`unpaid`, mas cancelar é o correto)
8. **Pix (opcional, plano anual avulso):** Settings → **Payment methods** → habilitar Pix →
   depois setar `STRIPE_PIX_ENABLED=true` (backend) e `NEXT_PUBLIC_BILLING_PIX_ENABLED=true`
   (frontend) — os dois juntos. Valor cobrado: `STRIPE_PIX_ANNUAL_AMOUNT_CENTS` (padrão R$790)
7. Em desenvolvimento, use `stripe listen --forward-to localhost:8000/billing/webhook` e copie
   o webhook secret impresso no terminal como `STRIPE_WEBHOOK_SECRET`

### Google OAuth (Leadscore via Sheets)
1. Acesse https://console.cloud.google.com/apis/credentials no projeto Google Cloud
2. Em "OAuth 2.0 Client IDs", abra o client (ou crie um do tipo "Web application")
3. Adicione como Authorized redirect URI: `https://hookifyads.com/callback/google`
4. Copie Client ID e Client Secret para `GOOGLE_OAUTH_CLIENT_ID` e `GOOGLE_OAUTH_CLIENT_SECRET`
5. Confirme que as APIs "Google Sheets API" e "Google Drive API" estão habilitadas no projeto

