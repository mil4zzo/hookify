"""Sandbox de SQL do Chat Analista — a unica porta do modelo para o banco.

O modelo escreve SQL livre; este modulo o executa numa CONEXAO DIRETA ao
Postgres como o papel de login `chat_readonly` (migration 150), fora do
PostgREST e fora do service role. O papel nao e membro de nada, nao tem
BYPASSRLS, so enxerga o schema `chat` (views), e carrega no proprio ALTER ROLE
o statement_timeout de 10 s, o read-only e o search_path. Por que nao por
PostgREST: `SET ROLE` e proibido em SECURITY DEFINER e `set_config('role', …)`
escapa via `authenticator` (revisao do design, 8.1 #1–#2).

Como cada consulta roda (a ordem importa — ver 6.2 do design):
  BEGIN (read only)
  SET LOCAL statement_timeout = '10s'      -- statement PROPRIO, anterior ao do modelo
  select set_config('app.chat_scope_token', $1, true)   -- token como bind param
  select coalesce(jsonb_agg(t), '[]') from (select * from (
    <SQL do modelo>
  ) q limit 501) t                          -- subquery: ';', DDL, DML e comentario
                                            -- aberto viram erro de sintaxe
O escopo (packs, dono, evento, corte de MQL, cerca) esta em chat.query_scopes,
que o papel NAO le: as views chamam chat.scope(), que so devolve a linha do
token que esta no GUC. Token errado => 0 linhas.

Limites: 500 linhas / ~40 KB sao limite de SAIDA (o resultado entra no
contexto do modelo). O teto de CUSTO no banco e statement_timeout x tamanho do
pool (1 conexao por worker, dec. 28 — banco Micro de 60 conexoes).

Pool: asyncpg, min_size=0 (nao segura conexao a toa), max_size=1 por processo,
statement_cache_size=0 (obrigatorio no Supavisor em transaction mode: prepared
statement nomeado quebra com "prepared statement does not exist").
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from app.core import config

logger = logging.getLogger(__name__)

_pool: Any = None
_pool_lock: Optional[asyncio.Lock] = None


class SandboxUnavailable(RuntimeError):
    """Sem CHAT_DATABASE_URL: o sandbox nao existe neste ambiente."""


@dataclass
class QueryResult:
    rows: list[dict]
    truncated_reason: Optional[str]     # 'rows' | 'bytes' | None
    duration_ms: int
    error: Optional[str] = None         # mensagem legivel pelo modelo (e pelo usuario)
    sqlstate: Optional[str] = None      # do Postgres, ou um dos nossos: EMPTY | UNAVAILABLE | BUSY

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def truncated(self) -> bool:
        return self.truncated_reason is not None

    def as_tool_payload(self) -> dict:
        """O que volta para o modelo como tool_result."""
        if not self.ok:
            return {"error": self.error, "sqlstate": self.sqlstate, "duration_ms": self.duration_ms}
        payload: dict[str, Any] = {"rows": self.rows, "row_count": len(self.rows), "duration_ms": self.duration_ms}
        if self.truncated:
            payload["truncated"] = True
            payload["truncated_reason"] = self.truncated_reason
            payload["hint"] = (
                "Resultado cortado. Agregue no banco (group by / sum) ou filtre mais — "
                "o limite e de 500 linhas e ~40 KB por consulta."
            )
        return payload


# comentario de linha no FIM do texto (sem quebra de linha depois dele)
_TRAILING_LINE_COMMENT = re.compile(r"--[^\n]*\Z")


def build_wrapper(sql: str, max_rows: int = config.CHAT_SANDBOX_MAX_ROWS) -> str:
    """Embute o SQL do modelo como subquery.

    Um ';' no FIM e inofensivo e comum (o modelo termina a frase) — sai, assim
    como um comentario '-- ...' de fim de texto (`select ...; -- top gastos`).
    Um ';' no MEIO continua dentro da subquery e vira erro de sintaxe, que e o
    que deve ser: a gramatica, nao uma blocklist, e o que impede DDL/DML. A
    quebra de linha antes do fechamento impede que um '--' remanescente engula
    o ') q'.
    """
    body = (sql or "").strip()
    while True:
        before = body
        body = _TRAILING_LINE_COMMENT.sub("", body).rstrip()
        while body.endswith(";"):
            body = body[:-1].rstrip()
        if body == before:
            break
    if not body:
        raise ValueError("SQL vazio")
    return (
        "select coalesce(jsonb_agg(t), '[]'::jsonb) from (select * from (\n"
        f"{body}\n"
        f") q limit {int(max_rows) + 1}) t"
    )


def cap_rows(rows: list[dict], max_rows: int, max_bytes: int) -> tuple[list[dict], Optional[str]]:
    """Aplica os dois tetos de saida. Devolve (linhas, motivo do corte ou None)."""
    reason: Optional[str] = None
    if len(rows) > max_rows:
        rows = rows[:max_rows]
        reason = "rows"
    total = 2  # "[]"
    kept: list[dict] = []
    for row in rows:
        size = len(json.dumps(row, ensure_ascii=False, default=str)) + 1
        if total + size > max_bytes and kept:
            reason = reason or "bytes"
            break
        total += size
        kept.append(row)
    return kept, reason


async def get_pool():
    """Pool por processo, criado na primeira consulta (nunca no startup)."""
    global _pool, _pool_lock
    if _pool is not None:
        return _pool
    if not config.CHAT_DATABASE_URL:
        raise SandboxUnavailable("CHAT_DATABASE_URL nao configurada — o sandbox do chat esta desligado")
    if _pool_lock is None:
        _pool_lock = asyncio.Lock()
    async with _pool_lock:
        if _pool is None:
            import asyncpg  # dependencia so do chat; import tardio para a suite sem ele

            _pool = await asyncpg.create_pool(
                config.CHAT_DATABASE_URL,
                min_size=0,
                max_size=config.CHAT_SANDBOX_POOL_SIZE,
                statement_cache_size=0,
            )
            logger.info("[chat] pool do sandbox criado (max_size=%s)", config.CHAT_SANDBOX_POOL_SIZE)
    return _pool


async def close_pool() -> None:
    """Fecha o pool E solta o lock: os dois pertencem ao event loop em que nasceram."""
    global _pool, _pool_lock
    pool, _pool, _pool_lock = _pool, None, None
    if pool is not None:
        await pool.close()


_TIMEOUT_MSG = (
    "A consulta passou do limite de {s} s e foi cancelada. Filtre mais (menos dias, "
    "menos anuncios) ou agregue no banco em vez de listar linhas."
)
_ROLLBACK_GRACE_S = 3.0  # alem do timeout do cliente, para o ROLLBACK de uma resposta normal

_BUSY_MSG = (
    "O sandbox esta ocupado com outra consulta (uma conexao por processo). Esta consulta "
    "NAO rodou — nao a reescreva; tente de novo em alguns segundos."
)


async def run_query(sql: str, token: str, params: Optional[Sequence[Any]] = None,
                    max_rows: Optional[int] = None, max_bytes: Optional[int] = None, *,
                    timeout_s: Optional[int] = None) -> QueryResult:
    """Executa o SQL no sandbox. Nunca levanta: erro volta em QueryResult.

    `max_rows`/`max_bytes`: tetos de saida maiores so para ferramenta que consome as linhas
    ela mesma (explain_change precisa de TODAS as linhas para a conta fechar); o que vai ao
    modelo continua cortado pelos tetos do config.

    `params` sao bind params ($1, $2...) — so o codigo das ferramentas usa: nome de
    anuncio e texto de terceiros e nunca e colado no SQL. O SQL do modelo vem sem.
    `timeout_s` (so o codigo das ferramentas): teto MENOR que o padrao para consulta
    opcional (o perfil do `contexto`); o cliente espera a mesma folga de sempre alem dele.
    """
    stmt_s = min(int(timeout_s), config.CHAT_SANDBOX_STATEMENT_TIMEOUT_S) if timeout_s else config.CHAT_SANDBOX_STATEMENT_TIMEOUT_S
    client_s = config.CHAT_SANDBOX_CLIENT_TIMEOUT_S - (config.CHAT_SANDBOX_STATEMENT_TIMEOUT_S - stmt_s)
    t0 = time.perf_counter()

    def _ms() -> int:
        return int((time.perf_counter() - t0) * 1000)

    def _fail(error: str, sqlstate: str) -> QueryResult:
        return QueryResult([], None, _ms(), error=error, sqlstate=sqlstate)

    try:
        wrapper = build_wrapper(sql, max_rows or config.CHAT_SANDBOX_MAX_ROWS)
    except ValueError as exc:
        return _fail(str(exc), "EMPTY")

    # Tudo que pode dar errado ANTES de a consulta existir (sem URL, asyncpg
    # ausente na imagem, pooler recusando a conexao) e "sandbox indisponivel",
    # nunca uma excecao: o loop do agente le um tool_result, nao um traceback.
    try:
        pool = await get_pool()
    except SandboxUnavailable as exc:
        return _fail(str(exc), "UNAVAILABLE")
    except Exception as exc:  # noqa: BLE001
        logger.exception("[chat] pool do sandbox indisponivel")
        return _fail(f"Sandbox indisponivel: {type(exc).__name__}", "UNAVAILABLE")

    import asyncpg

    # Esperar pela UNICA conexao do processo e capacidade, nao custo da consulta:
    # o modelo precisa saber que a consulta nao rodou (senao reescreve o que
    # estava certo e queima as 3 tentativas).
    try:
        conn_ctx = pool.acquire(timeout=15)
        conn = await conn_ctx.__aenter__()
    except (asyncio.TimeoutError, TimeoutError):
        return _fail(_BUSY_MSG, "BUSY")
    except Exception as exc:  # noqa: BLE001
        logger.exception("[chat] falha ao pegar conexao do sandbox")
        return _fail(f"Sandbox indisponivel: {type(exc).__name__}", "UNAVAILABLE")

    answered = False  # o servidor respondeu (linhas ou erro): a conexao volta limpa ao pool
    try:
        # O prazo cobre tambem o ROLLBACK. Depois de um timeout do cliente o asyncpg
        # espera o servidor confirmar o cancelamento sem prazo nenhum, e o pooler em
        # modo transacao (6543) pode nunca confirmar: a unica conexao do processo ficou
        # presa e toda consulta seguinte voltou BUSY por 20+ min (10/12, EI.32).
        async with asyncio.timeout(client_s + _ROLLBACK_GRACE_S):
            async with conn.transaction(readonly=True):
                # statement PROPRIO, anterior ao do modelo: e o teto de CUSTO no
                # servidor. O ALTER ROLE de 10 s e a rede de seguranca por baixo.
                await conn.execute(
                    f"SET LOCAL statement_timeout = '{stmt_s}s'"
                )
                await conn.fetchval("select set_config('app.chat_scope_token', $1, true)", str(token))
                # Um unico backstop no cliente (cancela no servidor se o pooler engolir
                # o timeout); o asyncpg ja levanta TimeoutError por si.
                raw = await conn.fetchval(wrapper, *(params or ()), timeout=client_s)
        answered = True
    except asyncpg.QueryCanceledError:
        answered = True
        return _fail(_TIMEOUT_MSG.format(s=stmt_s), "57014")
    except asyncpg.PostgresError as exc:
        answered = True
        # A mensagem do Postgres e o que o modelo precisa para corrigir a consulta
        # (coluna inexistente, tipo errado). detail/hint quando existem.
        parts = [getattr(exc, "message", None) or str(exc)]
        for attr in ("detail", "hint"):
            v = getattr(exc, attr, None)
            if v:
                parts.append(v)
        return _fail(" — ".join(parts), getattr(exc, "sqlstate", None) or "XX000")
    except (asyncio.TimeoutError, TimeoutError):
        return _fail(_TIMEOUT_MSG.format(s=client_s), "57014")
    except Exception as exc:  # noqa: BLE001 — o loop do agente nunca pode cair por causa do sandbox
        logger.exception("[chat] falha inesperada no sandbox")
        return _fail(f"Falha no sandbox: {type(exc).__name__}", "XX000")
    finally:
        if not answered:
            # Sem resposta do servidor o estado da conexao e incerto: derruba, e o
            # pool abre outra na proxima consulta (a do servidor morre no statement_timeout).
            conn.terminate()
        await conn_ctx.__aexit__(None, None, None)

    rows_any = json.loads(raw) if isinstance(raw, (str, bytes)) else (raw or [])
    rows = [r for r in rows_any if isinstance(r, dict)]
    kept, reason = cap_rows(rows, max_rows or config.CHAT_SANDBOX_MAX_ROWS, max_bytes or config.CHAT_SANDBOX_MAX_BYTES)
    return QueryResult(kept, reason, _ms())
