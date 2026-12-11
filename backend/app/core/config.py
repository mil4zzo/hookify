import logging
import os
from pathlib import Path
from dotenv import load_dotenv

_log = logging.getLogger(__name__)


def _rpc_escolhida(env: str, aceitos: tuple[str, ...], padrao: str) -> str:
    """Nome de função vindo do ambiente, restrito a uma lista.

    Nome fora da lista NÃO é ignorado em silêncio: é justamente na hora do rollback
    (madrugada, com pressa) que um valor errado deixa o app apontando para a função que
    se acabou de derrubar. Um `environment:` do compose que não resolve também chega
    aqui como string vazia (ver memória compose_environment_overrides_envfile)."""
    valor = os.getenv(env, "").strip()
    if valor and valor not in aceitos:
        _log.warning("[config] %s=%r fora da lista %s; usando %s", env, valor, aceitos, padrao)
    return valor if valor in aceitos else padrao

# Carregar .env do diretório backend
backend_dir = Path(__file__).parent.parent.parent
env_path = backend_dir / ".env"
load_dotenv(env_path)

CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000,https://localhost:3000,http://localhost:8501").split(",") if o.strip()]

# Guard de boot: "*" + credenciais é a combinação que transforma o CORS numa porta
# aberta — o Starlette passa a ecoar QUALQUER Origin junto com os cookies/Authorization
# da vítima, e aí qualquer site consegue ler os dados de um usuário logado. O app usa
# allow_credentials=True (necessário), então "*" NUNCA pode entrar em CORS_ORIGINS.
# Falhar no import (container não sobe) é melhor que subir silenciosamente inseguro:
# o erro típico é alguém pôr CORS_ORIGINS=* "só pra destravar um teste".
if "*" in CORS_ORIGINS:
    raise RuntimeError(
        "CORS_ORIGINS não pode conter '*': o backend usa allow_credentials=True e a "
        "combinação '*' + credenciais expõe os dados de qualquer usuário logado a "
        "qualquer site. Liste as origens explicitamente (ex.: https://hookifyads.com)."
    )

# Meta Graph API – versão centralizada
META_API_VERSION = os.getenv("META_API_VERSION", "v24.0")
META_GRAPH_BASE_URL = f"https://graph.facebook.com/{META_API_VERSION}/"
# Duplicação de campanha (/campaign-launch) já roda na versão nova; o resto do app
# continua em META_API_VERSION até o upgrade geral.
META_LAUNCH_API_VERSION = os.getenv("META_LAUNCH_API_VERSION", "v26.0")
META_LAUNCH_GRAPH_BASE_URL = f"https://graph.facebook.com/{META_LAUNCH_API_VERSION}/"

FACEBOOK_CLIENT_ID = os.getenv("FACEBOOK_CLIENT_ID")
FACEBOOK_CLIENT_SECRET = os.getenv("FACEBOOK_CLIENT_SECRET")
FACEBOOK_AUTH_BASE_URL = os.getenv("FACEBOOK_AUTH_BASE_URL", f"https://www.facebook.com/{META_API_VERSION}/dialog/oauth")
FACEBOOK_TOKEN_URL = os.getenv("FACEBOOK_TOKEN_URL", f"https://graph.facebook.com/{META_API_VERSION}/oauth/access_token")

# Facebook OAuth scopes
# Nota: para obter o vídeo (Video.source) de anúncios de forma consistente, geralmente é necessário
# conseguir um Page Access Token. No Hookify, nós resolvemos isso via:
# /me/accounts (token de usuário + permissões adequadas).
# Em produção, permissões de Pages podem exigir App Review dependendo do cenário.
FACEBOOK_OAUTH_SCOPES = os.getenv(
    "FACEBOOK_OAUTH_SCOPES",
    "public_profile,email,ads_read,ads_management,pages_show_list,pages_read_engagement,business_management",
)

# Google OAuth / Sheets
GOOGLE_OAUTH_CLIENT_ID = os.getenv("GOOGLE_OAUTH_CLIENT_ID")
GOOGLE_OAUTH_CLIENT_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET")
# Opcional: usado apenas se você quiser fixar um redirect por ambiente
GOOGLE_OAUTH_REDIRECT_URI = os.getenv("GOOGLE_OAUTH_REDIRECT_URI")
GOOGLE_SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
GOOGLE_DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
GOOGLE_USERINFO_EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
GOOGLE_USERINFO_PROFILE_SCOPE = "https://www.googleapis.com/auth/userinfo.profile"
GOOGLE_OAUTH_SCOPES = f"{GOOGLE_SHEETS_SCOPE} {GOOGLE_DRIVE_SCOPE} {GOOGLE_USERINFO_EMAIL_SCOPE} {GOOGLE_USERINFO_PROFILE_SCOPE}"
GOOGLE_OAUTH_AUTH_BASE_URL = os.getenv(
    "GOOGLE_OAUTH_AUTH_BASE_URL",
    "https://accounts.google.com/o/oauth2/v2/auth",
)
GOOGLE_OAUTH_TOKEN_URL = os.getenv(
    "GOOGLE_OAUTH_TOKEN_URL",
    "https://oauth2.googleapis.com/token",
)

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
LOG_LEVEL = os.getenv("LOG_LEVEL", "info")

# Logging flags - controle de verbosidade dos logs httpx/httpcore
# LOG_AD_ID_TRUNCATED: trunca id=in.(...) para id=in.(...N IDs...) nos logs.
#   Use false para ver URLs completas.
# LOG_SUPPRESS_HTTPX: se true, não emite logs INFO do httpx/httpcore (só WARNING+).
#   Use false para ver requisições HTTP nos logs.
LOG_AD_ID_TRUNCATED = os.getenv("LOG_AD_ID_TRUNCATED", "true").lower() in ("true", "1", "yes")
LOG_SUPPRESS_HTTPX = os.getenv("LOG_SUPPRESS_HTTPX", "true").lower() in ("true", "1", "yes")
# LOG_META_USAGE: se true, loga headers de usage (x-app-usage, x-business-use-case-usage,
#   x-ad-account-usage) retornados pela Meta API em cada request.
#   Use para observar consumo de quota antes de atingir rate limit.
LOG_META_USAGE = os.getenv("LOG_META_USAGE", "false").lower() in ("true", "1", "yes")

# ---------------------------------------------------------------------------
# Tempos de espera: o BANCO desiste antes do CLIENTE
# ---------------------------------------------------------------------------
# Espelho, no código, do teto que a migration 159 gravou no banco para leituras
# feitas com o JWT do usuário (papel `authenticated`). Não é ele quem manda no
# banco — quem manda é a migration; esta constante existe para o backend
# conseguir GARANTIR que espera mais que ele.
#
# Se o cliente desiste primeiro, a consulta não para: segue rodando no banco sem
# ninguém para ler o resultado (a "consulta órfã"), e o erro que chega é um
# ReadTimeout ambíguo em vez do `57014` inequívoco do banco.
#
# Mudou o teto no banco? Mude aqui junto — e `tests/test_timeout_alinhado.py`
# confere que a ordem continua de pé.
DB_READ_STATEMENT_TIMEOUT_SECONDS = 20.0

# Folga do cliente sobre o banco: fila do PostgREST + serialização do JSON + rede.
POSTGREST_TIMEOUT_MARGIN_SECONDS = 5.0

# Teto mínimo de qualquer cliente de leitura. Abaixo disso a ordem se inverte.
MIN_POSTGREST_READ_TIMEOUT_SECONDS = (
    DB_READ_STATEMENT_TIMEOUT_SECONDS + POSTGREST_TIMEOUT_MARGIN_SECONDS
)

# O Manager segue a mesma regra (migration 199): o "teto de 40 s" da 164 nunca valeu
# (SET statement_timeout na função não muda o teto do comando) e saiu em 2026-12-04.

# Manager pela `fetch_manager_rankings_v161` (migration 161): todas as linhas, saída em
# colunas, e a rota só repassa os bytes. `false` volta ao caminho antigo (v155 +
# core_v2 + hidratação em Python, com o corte de 10 mil) sem novo deploy de código —
# é a volta atrás da 161. Ligado por padrão.
ANALYTICS_MANAGER_V161 = os.getenv("ANALYTICS_MANAGER_V161", "true").strip().lower() in ("true", "1", "yes")

# Qual função em colunas o caminho acima chama. A 162 devolve a MESMA resposta em
# pedaços (uma linha por campo) para não montar um JSON gigante dentro do banco: o
# pico de memória caiu de ~960 para ~400 MB no pior caso medido. Os leitores aceitam
# as duas formas, então `fetch_manager_rankings_v161` aqui é a volta atrás da 162
# sem deploy. Nome fora da lista vira a 162 (não se chama função arbitrária por env).
#
# A 170 é a v162 com a regra "métrica de vídeo não se aplica a anúncio de imagem"
# (a Meta às vezes manda plays num estático). MIGRATION ANTES DO DEPLOY: sem a 170
# aplicada, esta função não existe. `fetch_manager_rankings_v162` aqui é a volta
# atrás sem deploy — com ela, os plays espúrios voltam.
#
# A 184 é a v170 com `p_lead_period_starts` (vigências da economia do lead): sem cortes,
# a mesma resposta byte a byte. MIGRATION ANTES DO DEPLOY. Volta atrás sem deploy: a v170
# (a rota deixa de mandar os cortes e o navegador mostra o pack com vigência como
# indisponível, nunca com uma taxa só).
#
# A 201 é a v184 com o ENCERRADO: anúncio ativo cujo conjunto/campanha passou da data
# final sai como `ENDED` e deixa de contar em `active_count` (+ `ended_count`/`ended_at`).
# MIGRATION ANTES DO DEPLOY. Volta atrás sem deploy: a v184 (a tela volta a chamar de
# ativo o conjunto vencido).
#
# A 205 é a v201 com `p_touched_ids`: sem a lista, a mesma resposta byte a byte; com ela,
# só as linhas que contêm aqueles anúncios (o sync de status ao focar). MIGRATION ANTES
# DO DEPLOY. Volta atrás sem deploy: a v201 (a lista não vai e a tela volta inteira).
_MANAGER_COLUMNS_RPCS = ("fetch_manager_rankings_v161", "fetch_manager_rankings_v162",
                         "fetch_manager_rankings_v170", "fetch_manager_rankings_v184",
                         "fetch_manager_rankings_v201", "fetch_manager_rankings_v205")
ANALYTICS_MANAGER_COLUMNS_RPC = _rpc_escolhida(
    "ANALYTICS_MANAGER_COLUMNS_RPC", _MANAGER_COLUMNS_RPCS, "fetch_manager_rankings_v205")

# ATENÇÃO: voltar para a v162 aqui desfaz a regra de imagem SÓ nas linhas. A série do
# sparkline (171) e a curva (172) têm os seus próprios caminhos de volta — o da série é
# SQL (171_rollback.sql), o da curva é ANALYTICS_RETENTION_RPC.

# Qual função entrega o detalhe de uma entidade (o modal do anúncio: totais, série e
# curva). A 171 é a v158 com a mesma regra. MIGRATION ANTES DO DEPLOY. Volta atrás: a v158.
# A 184 é a v171 com `p_lead_period_starts` (mesma regra da do Manager). Volta atrás: a v171.
# A 193 é a v184 com `totals.mql_leadscore_min` por grupo (corte de MQL por linha); o
# Python conta o MQL de cada dia com ele. Volta atrás: a v184 (o corte volta a ser o da seleção).
# A 195 é a v193 com o corte pela regra única (mql_cut_of_packs); mesmo resultado. Volta atrás: a v193.
_ENTITY_RPCS = ("fetch_entity_performance_v158", "fetch_entity_performance_v171", "fetch_entity_performance_v184",
                "fetch_entity_performance_v193", "fetch_entity_performance_v195")
ANALYTICS_ENTITY_RPC = _rpc_escolhida(
    "ANALYTICS_ENTITY_RPC", _ENTITY_RPCS, "fetch_entity_performance_v195")

# As funções que aceitam `p_lead_period_starts`. Mandar o parâmetro a uma que não o
# conhece seria 404 do PostgREST: com a volta atrás, os cortes simplesmente não vão.
LEAD_PERIOD_RPCS = frozenset({"fetch_manager_rankings_v184", "fetch_manager_rankings_v201", "fetch_manager_rankings_v205",
                              "fetch_entity_performance_v184",
                              "fetch_entity_performance_v193", "fetch_entity_performance_v195"})

# (205) As funções que aceitam `p_touched_ids`. Com a volta atrás, a lista não vai e a
# resposta é a tela inteira — o navegador troca as linhas pela chave do mesmo jeito.
TOUCHED_IDS_RPCS = frozenset({"fetch_manager_rankings_v205"})

# Qual função desenha a curva de retenção de um grupo. A 172 é a v2 com a mesma regra
# de imagem. MIGRATION ANTES DO DEPLOY. Volta atrás: a v2.
_RETENTION_RPCS = ("fetch_manager_rankings_retention_v2", "fetch_manager_rankings_retention_v172")
ANALYTICS_RETENTION_RPC = _rpc_escolhida(
    "ANALYTICS_RETENTION_RPC", _RETENTION_RPCS, "fetch_manager_rankings_retention_v172")


# Supabase Auth (Frontend JWT validation and RLS usage)
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")  # NUNCA expor no frontend

# Rate limiting por usuário/IP (app.core.rate_limit). Desative apenas para
# debug local ou testes de carga controlados — nunca em produção.
RATE_LIMIT_ENABLED = os.getenv("RATE_LIMIT_ENABLED", "true").lower() in ("true", "1", "yes")

# Thumbnail cache (best-effort, não bloqueia refresh principal)
THUMB_CACHE_ENABLED = os.getenv("THUMB_CACHE_ENABLED", "true").lower() in ("true", "1", "yes")
try:
    THUMB_CACHE_MIN_TTL_SECONDS = int(os.getenv("THUMB_CACHE_MIN_TTL_SECONDS", "900"))
except ValueError:
    THUMB_CACHE_MIN_TTL_SECONDS = 900
THUMB_CACHE_MIN_TTL_SECONDS = max(0, THUMB_CACHE_MIN_TTL_SECONDS)

# JWKS URL para validar JWT emitidos pelo Supabase
# Conforme documentação: https://supabase.com/docs/guides/auth/jwts
# O endpoint correto é: /auth/v1/.well-known/jwks.json (público, não requer autenticação)
SUPABASE_JWKS_URL = os.getenv("SUPABASE_JWKS_URL") or (
    f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json" if SUPABASE_URL else None
)

# AssemblyAI (speech-to-text para transcrição de vídeos de anúncios)
ASSEMBLYAI_API_KEY = os.getenv("ASSEMBLYAI_API_KEY")

# Concorrência do batch de transcrição (vídeos processados em paralelo).
# A fila do AssemblyAI absorve excesso (fica "queued"); o limite real a observar
# é o rate limit da Meta na resolução de URL. "or" cobre var presente-mas-vazia.
try:
    TRANSCRIPTION_CONCURRENCY = int(os.getenv("TRANSCRIPTION_CONCURRENCY") or 20)
except ValueError:
    TRANSCRIPTION_CONCURRENCY = 20
TRANSCRIPTION_CONCURRENCY = max(1, TRANSCRIPTION_CONCURRENCY)

# Cadeia server-side do refresh: quando ON, o backend dispara o sync do
# Leadscore ao concluir o Meta (request com chain_sheets_after_meta) e o
# refresh-pack rejeita com 409 packs que já têm job ativo. OFF = orquestração
# 100% no frontend (comportamento legado). Rollback = desligar a flag.
REFRESH_SERVER_CHAIN_ENABLED = os.getenv("REFRESH_SERVER_CHAIN_ENABLED", "false").lower() in ("true", "1", "yes")

# Chave de criptografia para tokens de conectores (se usar app-level encryption)
ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY")

# Stripe billing
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET")
STRIPE_PRICE_INSIDER_MONTHLY = os.getenv("STRIPE_PRICE_INSIDER_MONTHLY")
STRIPE_PRICE_INSIDER_ANNUAL = os.getenv("STRIPE_PRICE_INSIDER_ANNUAL")
# Pix (pagamento anual avulso, sem renovação automática). Exige Pix habilitado
# no Stripe Dashboard. "or" cobre var presente-mas-vazia (compose override).
STRIPE_PIX_ENABLED = (os.getenv("STRIPE_PIX_ENABLED") or "").lower() == "true"
STRIPE_PIX_ANNUAL_AMOUNT_CENTS = int(os.getenv("STRIPE_PIX_ANNUAL_AMOUNT_CENTS") or 79000)
FRONTEND_BASE_URL = os.getenv("FRONTEND_BASE_URL", "http://localhost:3000")
 

# --- Teto de concorrencia de banco (ver app/core/db_concurrency.py) -----------
# O banco aceita 60 conexoes (3 reservadas p/ superuser, ~10 fixas do Auth) =>
# ~45 para a aplicacao. O backend roda `uvicorn --workers 4`, entao o teto REAL
# e DB_MAX_CONCURRENT_CALLS x 4 (estado de processo vale N vezes, mesma
# armadilha do rate limit em memoria). Default 8 => 32 no total, com folga.
# Subir isto sem subir max_connections do Postgres reabre o 53300 de 2026-08-24.
try:
    DB_MAX_CONCURRENT_CALLS = int(os.getenv("DB_MAX_CONCURRENT_CALLS") or 8)
except ValueError:
    DB_MAX_CONCURRENT_CALLS = 8
DB_MAX_CONCURRENT_CALLS = max(1, DB_MAX_CONCURRENT_CALLS)

# Espera maxima por um slot antes de falhar. Esperar e desejado (lento > caido),
# mas espera infinita so acumula thread parada segurando memoria.
try:
    DB_SLOT_ACQUIRE_TIMEOUT_S = float(os.getenv("DB_SLOT_ACQUIRE_TIMEOUT_S") or 20.0)
except ValueError:
    DB_SLOT_ACQUIRE_TIMEOUT_S = 20.0
DB_SLOT_ACQUIRE_TIMEOUT_S = max(1.0, DB_SLOT_ACQUIRE_TIMEOUT_S)

# Rede de seguranca: teto do threadpool de rotas sincronas por worker.
# Starlette usa 40 por padrao; com 4 workers sao 160 operacoes bloqueantes
# simultaneas possiveis. Nao substitui o semaforo acima (este corta TODO
# trabalho, inclusive chamada a Meta que nao usa conexao de banco) -- e so o
# limite superior do processo.
try:
    BACKEND_THREADPOOL_LIMIT = int(os.getenv("BACKEND_THREADPOOL_LIMIT") or 24)
except ValueError:
    BACKEND_THREADPOOL_LIMIT = 24
BACKEND_THREADPOOL_LIMIT = max(4, BACKEND_THREADPOOL_LIMIT)

# Abortar trabalho quando o navegador ja desligou (ver app/core/client_disconnect.py).
# Rota sincrona nao pode ser interrompida pelo framework; a checagem e cooperativa,
# feita em pontos seguros ANTES de trabalho somente-leitura e best-effort.
# Kill switch: desligar volta ao comportamento antigo (terminar tudo sempre).
CLIENT_DISCONNECT_ABORT_ENABLED = (
    os.getenv("CLIENT_DISCONNECT_ABORT_ENABLED", "true").lower() in ("true", "1", "yes")
)

# Sub-cota de background dentro do teto de banco (ver app/core/db_concurrency.py).
# Trabalho de background e MUITO mais paralelo que tela (transcricao 20 threads,
# miniaturas ate 16, uso da Meta 4). Sem cota ele ocupa todos os slots e a tela
# do usuario espera ate estourar. Deve ser MENOR que DB_MAX_CONCURRENT_CALLS —
# a diferenca e o que fica sempre reservado para requisicoes interativas.
try:
    DB_BACKGROUND_MAX_CONCURRENT_CALLS = int(os.getenv("DB_BACKGROUND_MAX_CONCURRENT_CALLS") or 5)
except ValueError:
    DB_BACKGROUND_MAX_CONCURRENT_CALLS = 5
DB_BACKGROUND_MAX_CONCURRENT_CALLS = max(1, min(DB_BACKGROUND_MAX_CONCURRENT_CALLS, DB_MAX_CONCURRENT_CALLS))


# ---------------------------------------------------------------------------
# Chat Analista (documentation/chat-analista-design.md, secao 6.8)
# ---------------------------------------------------------------------------
# Kill switch: desligado => toda rota do chat responde 503 antes de tocar em
# banco ou API. Padrao desligado: liga por ambiente, nunca por deploy.
CHAT_ENABLED = os.getenv("CHAT_ENABLED", "false").lower() in ("true", "1", "yes")
# Conexao DIRETA como o papel de login chat_readonly (migration 150), via pooler
# do Supabase em transaction mode (usuario `chat_readonly.<ref>`). NUNCA a URL do
# postgres nem do service role: o sandbox so e seguro porque este papel nao e
# membro de nada e so enxerga o schema `chat`.
CHAT_DATABASE_URL = os.getenv("CHAT_DATABASE_URL")
CHAT_MODEL = os.getenv("CHAT_MODEL", "claude-opus-5")
# Provedor do modelo. A interface LLMClient e a mesma (design dec. 10) — o loop, as
# ferramentas e o prompt nao mudam:
#   'anthropic'   (padrao) Messages API.
#   'openai'      Responses API: ferramentas COM raciocinio (familia gpt-5.6).
#   'openai-chat' Chat Completions: so para modelo sem raciocinio — a familia gpt-5.6
#                 recusa ferramentas+raciocinio nesse endpoint.
# Padrao 'openai' (gpt-5.6-terra) desde 21/09 — a familia Claude fica disponivel via
# CHAT_PROVIDER=anthropic sem mudar codigo, so trocando a variavel de ambiente. As
# DUAS chaves (ANTHROPIC_API_KEY e OPENAI_API_KEY) ficam sempre no .env, ativas ou
# nao: e o que torna a troca de 1 variavel + restart, e nao um redeploy.
CHAT_PROVIDER = (os.getenv("CHAT_PROVIDER") or "openai").strip().lower()
CHAT_OPENAI_MODEL = os.getenv("CHAT_OPENAI_MODEL", "gpt-5.6-terra")
CHAT_OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
# Esforco de raciocinio (familia gpt-5.6: none|low|medium|high|xhigh|max). Vazio =
# nao enviar (o modelo usa o proprio padrao, 'medium' no terra). Com 'openai' vai em
# `reasoning.effort`; com 'openai-chat' em `reasoning_effort` (e la o cliente cai para
# 'none' sozinho quando a API recusa ferramentas+raciocinio).
CHAT_OPENAI_REASONING_EFFORT = (os.getenv("CHAT_OPENAI_REASONING_EFFORT") or "").strip().lower()


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    """int de env com default e faixa [lo, hi]. (Os blocos try/int acima sao
    anteriores e ficam como estao; knob novo usa este.)"""
    try:
        v = int(os.getenv(name) or default)
    except ValueError:
        v = default
    return max(lo, min(v, hi))


# Saida de uma consulta (entra no contexto do modelo): linhas e bytes.
CHAT_SANDBOX_MAX_ROWS = _env_int("CHAT_SANDBOX_MAX_ROWS", 500, 50, 5000)
CHAT_SANDBOX_MAX_BYTES = _env_int("CHAT_SANDBOX_MAX_BYTES", 40_000, 5_000, 400_000)
# Timeout no servidor (tambem gravado no ALTER ROLE) e no cliente (cancela a query).
CHAT_SANDBOX_STATEMENT_TIMEOUT_S = _env_int("CHAT_SANDBOX_STATEMENT_TIMEOUT_S", 10, 2, 60)
CHAT_SANDBOX_CLIENT_TIMEOUT_S = _env_int("CHAT_SANDBOX_CLIENT_TIMEOUT_S", 12, 3, 90)
# Perfil dos dados no `contexto` (opcional): teto proprio, menor que o do run_query, para o
# contexto nunca esperar 10 s por um resumo. Estourou = o contexto sai sem o perfil.
CHAT_PROFILE_TIMEOUT_S = _env_int("CHAT_PROFILE_TIMEOUT_S", 6, 2, 10)
# 1 conexao por worker (dec. 28): banco Micro de 60 conexoes ja caiu por esgotamento.
CHAT_SANDBOX_POOL_SIZE = _env_int("CHAT_SANDBOX_POOL_SIZE", 1, 1, 4)
# Escopo de uma mensagem em chat.query_scopes (apagado no fim; sweep pega orfaos).
CHAT_SCOPE_TTL_S = _env_int("CHAT_SCOPE_TTL_S", 300, 30, 900)
# Packs por conversa (e por chamada do MCP). 5 na fase de testes, 10 desde 23/09, sem teto
# de produto desde 05/12: 200 é só o teto técnico do corpo da requisição. Mais packs = mais
# linhas por consulta contra o MESMO statement_timeout do sandbox; o estouro volta como erro
# para o modelo (que refaz mais estreita) e fica no log como "pack_timeout" com o nº de
# packs. Se aparecer com frequência, volte o teto por env (ex.: CHAT_MAX_PACKS=10).
CHAT_MAX_PACKS = _env_int("CHAT_MAX_PACKS", 200, 1, 200)
# Freios de custo (passo 4 do plano; declarados aqui para ficarem num lugar so).
CHAT_DAILY_MESSAGE_QUOTA = _env_int("CHAT_DAILY_MESSAGE_QUOTA", 40, 1, 10_000)
CHAT_MAX_OUTPUT_TOKENS = _env_int("CHAT_MAX_OUTPUT_TOKENS", 4_000, 256, 32_000)
CHAT_MAX_INPUT_TOKENS_PER_MESSAGE = _env_int("CHAT_MAX_INPUT_TOKENS_PER_MESSAGE", 400_000, 20_000, 4_000_000)
CHAT_MAX_TURNS = _env_int("CHAT_MAX_TURNS", 15, 1, 50)
CHAT_MAX_SECONDS = _env_int("CHAT_MAX_SECONDS", 180, 30, 900)
# Teto de saida por chamada no Responses API. O RACIOCINIO conta dentro dele: com o
# teto de resposta (4.000) o modelo pode gastar tudo pensando e devolver nada. Pior
# caso por chamada no terra: 16.000 x US$12/M = US$0,19.
CHAT_OPENAI_MAX_OUTPUT_TOKENS = _env_int("CHAT_OPENAI_MAX_OUTPUT_TOKENS", 16_000, 1_000, 128_000)
# Chave da Anthropic: a SDK le ANTHROPIC_API_KEY sozinha; declarada aqui para o
# readiness/kill switch saber que existe sem importar a SDK.
CHAT_ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
# Historico reenviado ao modelo por mensagem (so texto; ~30k tokens ~ 4 chars/token).
CHAT_HISTORY_MAX_CHARS = _env_int("CHAT_HISTORY_MAX_CHARS", 120_000, 10_000, 600_000)
# Ferramentas get_creatives / get_transcripts (design 6.4).
CHAT_CREATIVES_MAX_ADS = _env_int("CHAT_CREATIVES_MAX_ADS", 20, 1, 100)
CHAT_TRANSCRIPTS_MAX_ADS = _env_int("CHAT_TRANSCRIPTS_MAX_ADS", 10, 1, 50)
CHAT_TRANSCRIPT_MAX_CHARS = _env_int("CHAT_TRANSCRIPT_MAX_CHARS", 8_000, 500, 60_000)
# Cota diaria reseta a meia-noite deste fuso (design 6.6).
CHAT_QUOTA_TIMEZONE = os.getenv("CHAT_QUOTA_TIMEZONE", "America/Sao_Paulo")


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(os.getenv(name) or default)
    except ValueError:
        v = default
    return max(lo, min(v, hi))


# Preco assumido por milhao de tokens (design 6.8: US$5 entrada / US$25 saida;
# escrita de cache 1,25x e leitura 0,1x da entrada). So para o custo ESTIMADO
# gravado em chat_messages.usage — a fatura real e a do console da Anthropic.
CHAT_PRICE_INPUT_USD_PER_MTOK = _env_float("CHAT_PRICE_INPUT_USD_PER_MTOK", 5.0, 0.0, 1000.0)
CHAT_PRICE_OUTPUT_USD_PER_MTOK = _env_float("CHAT_PRICE_OUTPUT_USD_PER_MTOK", 25.0, 0.0, 1000.0)
CHAT_PRICE_CACHE_WRITE_MULT = _env_float("CHAT_PRICE_CACHE_WRITE_MULT", 1.25, 0.0, 10.0)
CHAT_PRICE_CACHE_READ_MULT = _env_float("CHAT_PRICE_CACHE_READ_MULT", 0.1, 0.0, 10.0)

# ---------------------------------------------------------------------------
# Modelos que o chat oferece na tela (seletor do drawer). Cada pergunta escolhe o seu;
# o custo gravado em chat_messages.usage usa o preco DO MODELO QUE RESPONDEU.
# Precos em US$/milhao de tokens. OpenAI: tabela oficial depois do corte de
# 2026-07-30 (Luna -80%, Terra -20%). Cache: os multiplicadores globais acima.
# Modelo fora do catalogo (CHAT_OPENAI_MODEL/CHAT_MODEL antigos) cai no preco global.
# ---------------------------------------------------------------------------
CHAT_MODEL_CATALOG: dict[str, dict] = {
    "gpt-5.6-terra": {"provider": "openai", "label": "Terra", "input": 2.0, "output": 12.0},
    "gpt-5.6-luna": {"provider": "openai", "label": "Luna", "input": 0.20, "output": 1.20},
    # Fora da lista padrao: a Anthropic recusa a conta ate a verificacao de identidade
    # da organizacao (visto em 22/09). Para ligar: CHAT_MODELS=...,claude-opus-5
    "claude-opus-5": {"provider": "anthropic", "label": "Claude Opus 5", "input": 5.0, "output": 25.0},
}
# Quais aparecem no seletor, na ordem. Nome desconhecido e ignorado com aviso.
_chat_models_env = [m.strip() for m in (os.getenv("CHAT_MODELS") or "gpt-5.6-terra,gpt-5.6-luna").split(",") if m.strip()]
for _m in _chat_models_env:
    if _m not in CHAT_MODEL_CATALOG:
        _log.warning("[config] CHAT_MODELS: %r nao esta no catalogo %s; ignorado", _m, list(CHAT_MODEL_CATALOG))
CHAT_MODELS: list[str] = [m for m in _chat_models_env if m in CHAT_MODEL_CATALOG] or ["gpt-5.6-terra"]
# O que vem marcado quando o usuario nunca escolheu. Compatibilidade: sem
# CHAT_DEFAULT_MODEL, vale o modelo das variaveis antigas (CHAT_PROVIDER + modelo).
_default_legacy = CHAT_OPENAI_MODEL if CHAT_PROVIDER.startswith("openai") else CHAT_MODEL
CHAT_DEFAULT_MODEL: str = (os.getenv("CHAT_DEFAULT_MODEL") or "").strip() or _default_legacy
if CHAT_DEFAULT_MODEL not in CHAT_MODELS:
    CHAT_DEFAULT_MODEL = CHAT_MODELS[0]

# Quem escreve o TITULO da conversa (uma vez por conversa, depois da primeira resposta):
# o modelo mais barato do catalogo, nunca o que respondeu. Vazio, ou nome fora do
# catalogo, volta para o titulo tirado da primeira linha da resposta (custo zero).
# Nao precisa estar em CHAT_MODELS: titulo nao e escolha do usuario.
CHAT_TITLE_MODEL: str = (os.getenv("CHAT_TITLE_MODEL") or "gpt-5.6-luna").strip()
if CHAT_TITLE_MODEL and CHAT_TITLE_MODEL not in CHAT_MODEL_CATALOG:
    _log.warning("[config] CHAT_TITLE_MODEL=%r nao esta no catalogo; titulo sai da resposta",
                 CHAT_TITLE_MODEL)
    CHAT_TITLE_MODEL = ""
# O titulo e enfeite: se demorar, fica o da resposta. Teto curto de proposito.
CHAT_TITLE_TIMEOUT_S = _env_int("CHAT_TITLE_TIMEOUT_S", 20, 3, 60)

