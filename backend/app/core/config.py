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

# Exceção de propósito (migration 164, decisão do idealizador em 16/09): a função
# do Manager tem teto PRÓPRIO de 40 s no banco — uma seleção enorme é pesada de
# verdade, e esperar vale mais do que um erro. As demais leituras seguem em 20 s.
MANAGER_STATEMENT_TIMEOUT_SECONDS = 40.0
MIN_MANAGER_READ_TIMEOUT_SECONDS = MANAGER_STATEMENT_TIMEOUT_SECONDS + POSTGREST_TIMEOUT_MARGIN_SECONDS

try:
    ANALYTICS_MANAGER_POSTGREST_TIMEOUT_SECONDS = float(
        os.getenv("ANALYTICS_MANAGER_POSTGREST_TIMEOUT_SECONDS", "45")
    )
except ValueError:
    ANALYTICS_MANAGER_POSTGREST_TIMEOUT_SECONDS = MIN_MANAGER_READ_TIMEOUT_SECONDS
# Piso pela REGRA, não por sanidade genérica: um `max(1.0, ...)` aceitava 2 s
# vindos do .env e invertia a ordem em produção sem ninguém notar. Todo caminho que
# chama a função do Manager tem de usar este cliente (`_get_analytics_supabase`).
ANALYTICS_MANAGER_POSTGREST_TIMEOUT_SECONDS = max(
    MIN_MANAGER_READ_TIMEOUT_SECONDS, ANALYTICS_MANAGER_POSTGREST_TIMEOUT_SECONDS
)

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
_MANAGER_COLUMNS_RPCS = ("fetch_manager_rankings_v161", "fetch_manager_rankings_v162",
                         "fetch_manager_rankings_v170", "fetch_manager_rankings_v184")
ANALYTICS_MANAGER_COLUMNS_RPC = _rpc_escolhida(
    "ANALYTICS_MANAGER_COLUMNS_RPC", _MANAGER_COLUMNS_RPCS, "fetch_manager_rankings_v184")

# ATENÇÃO: voltar para a v162 aqui desfaz a regra de imagem SÓ nas linhas. A série do
# sparkline (171) e a curva (172) têm os seus próprios caminhos de volta — o da série é
# SQL (171_rollback.sql), o da curva é ANALYTICS_RETENTION_RPC.

# Qual função entrega o detalhe de uma entidade (o modal do anúncio: totais, série e
# curva). A 171 é a v158 com a mesma regra. MIGRATION ANTES DO DEPLOY. Volta atrás: a v158.
# A 184 é a v171 com `p_lead_period_starts` (mesma regra da do Manager). Volta atrás: a v171.
# A 193 é a v184 com `totals.mql_leadscore_min` por grupo (corte de MQL por linha); o
# Python conta o MQL de cada dia com ele. Volta atrás: a v184 (o corte volta a ser o da seleção).
_ENTITY_RPCS = ("fetch_entity_performance_v158", "fetch_entity_performance_v171", "fetch_entity_performance_v184",
                "fetch_entity_performance_v193")
ANALYTICS_ENTITY_RPC = _rpc_escolhida(
    "ANALYTICS_ENTITY_RPC", _ENTITY_RPCS, "fetch_entity_performance_v193")

# As funções que aceitam `p_lead_period_starts`. Mandar o parâmetro a uma que não o
# conhece seria 404 do PostgREST: com a volta atrás, os cortes simplesmente não vão.
LEAD_PERIOD_RPCS = frozenset({"fetch_manager_rankings_v184", "fetch_entity_performance_v184", "fetch_entity_performance_v193"})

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
