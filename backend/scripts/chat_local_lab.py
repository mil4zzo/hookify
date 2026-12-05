# -*- coding: utf-8 -*-
"""Laboratorio como banco do Chat Analista — para testar LOCAL sem tocar producao.

ATUALIZADO em 21/09: as migrations 149/150 JA ESTAO em producao. Este modulo
continua existindo como atalho GRATIS (sem gastar consulta no chat_readonly de
producao) — mas os dois dubles abaixo sao, de proposito, o que NAO substitui o
teste real (ver nota no fim do docstring). Este modulo devolve dois dubles que
falam SQL direto com o lab e substituem, SO NA MAQUINA DE DESENVOLVIMENTO:

  * `LabChatStore`  -> o `SupabaseChatStore` (conversas, mensagens, lease)
  * `LabSb`         -> o cliente `service_role` que `scope.py` e `tools.py`
                       usam para as RPCs (`chat_open_scope`, `detect_pack_conflicts`)
                       e para ler `ad_transcriptions`

O sandbox de SQL (o papel `chat_readonly`) ja aponta para o lab por
`CHAT_DATABASE_URL` — este modulo cuida do RESTO, que normalmente iria pelo
PostgREST de producao.

Nada disto entra em `app/`: os scripts que usam este modulo aplicam os dubles
por monkeypatch em `app.routes.chat`. O codigo de producao fica intocado.

Fidelidade: os valores voltam como o PostgREST devolveria (uuid/data/hora como
STRING), porque as rotas serializam esses dicts direto para JSON.

O que este arranjo NAO cobre: o proprio `SupabaseChatStore` (as chamadas
PostgREST) e a RLS — os dois so podem ser exercitados contra o Supabase de
verdade. Com 149/150 em producao, isso ja e possivel: rode `python app/main.py`
normal com CHAT_DATABASE_URL apontando para o pooler de producao.
"""
from __future__ import annotations

import os
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

DEFAULT_LAB_DSN = "postgresql://hookify_lab:lab_hookify_2026@127.0.0.1:5432/hookify_lab"
SANDBOX_LAB_URL = "postgresql://chat_readonly:lab_chat@127.0.0.1:5432/hookify_lab"

# Colunas jsonb (vao como Jsonb) e casts explicitos (o placeholder e sem tipo).
_JSONB_COLS = {"progress", "tool_calls", "usage"}
_CASTS = {
    "id": "uuid",
    "conversation_id": "uuid",
    "user_id": "uuid",
    "message_id": "uuid",
    "pack_ids": "uuid[]",
    "focus_date_start": "date",
    "focus_date_stop": "date",
    "cancel_requested_at": "timestamptz",
    "archived_at": "timestamptz",
    "completed_at": "timestamptz",
    "busy_until": "timestamptz",
}


def lab_dsn() -> str:
    """DSN do laboratorio. Recusa qualquer coisa que pareca o Supabase."""
    dsn = os.environ.get("CHAT_LAB_DSN") or DEFAULT_LAB_DSN
    low = dsn.lower()
    if "supabase.co" in low or "supabase.com" in low or "pooler.supabase" in low:
        raise SystemExit("RECUSADO: CHAT_LAB_DSN aponta para o Supabase. Este atalho e so para o laboratorio local.")
    return dsn


def assert_sandbox_is_lab() -> str:
    """CHAT_DATABASE_URL (o papel chat_readonly) tambem tem de ser o lab."""
    url = os.environ.get("CHAT_DATABASE_URL") or ""
    if not url:
        os.environ["CHAT_DATABASE_URL"] = url = SANDBOX_LAB_URL
    if "supabase" in url.lower():
        raise SystemExit("RECUSADO: CHAT_DATABASE_URL aponta para o Supabase. Use o laboratorio local.")
    return url


def _jsonable(value: Any) -> Any:
    """UUID/date/datetime/Decimal -> string ou numero, como o PostgREST devolveria."""
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def _row(row: Optional[dict]) -> Optional[dict]:
    return None if row is None else {k: _jsonable(v) for k, v in row.items()}


def _bind(col: str, value: Any) -> tuple[str, Any]:
    """(placeholder com cast, valor adaptado) para uma coluna."""
    if col in _JSONB_COLS:
        return "%s", Jsonb(value if value is not None else [])
    cast = _CASTS.get(col)
    return (f"%s::{cast}" if cast else "%s"), value


class _Res:
    def __init__(self, data: Any, count: Optional[int] = None):
        self.data = data
        self.count = count


class LabDb:
    """Uma conexao por chamada: o loop do agente chama de varias threads
    (`asyncio.to_thread`) e conexao do psycopg nao e compartilhavel."""

    def __init__(self, dsn: Optional[str] = None):
        self.dsn = dsn or lab_dsn()

    def query(self, sql: str, params: Optional[tuple] = None) -> list[dict]:
        with psycopg.connect(self.dsn, row_factory=dict_row, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params or ())
                if cur.description is None:
                    return []
                return [dict(r) for r in cur.fetchall()]

    def one(self, sql: str, params: Optional[tuple] = None) -> Optional[dict]:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def scalar(self, sql: str, params: Optional[tuple] = None) -> Any:
        row = self.one(sql, params)
        return None if row is None else next(iter(row.values()))


class LabChatStore:
    """Mesma interface de `SupabaseChatStore`, falando SQL com o lab."""

    def __init__(self, db: Optional[LabDb] = None):
        self.db = db or LabDb()

    # -- conversas ---------------------------------------------------------
    def get_conversation(self, conversation_id: str) -> Optional[dict]:
        return _row(self.db.one("select * from public.chat_conversations where id = %s::uuid", (conversation_id,)))

    def list_conversations(self, user_id: str, limit: int = 50) -> list[dict]:
        rows = self.db.query(
            "select * from public.chat_conversations where user_id = %s::uuid and archived_at is null "
            "order by updated_at desc limit %s",
            (user_id, int(limit)),
        )
        return [_row(r) for r in rows]

    def insert_conversation(self, row: dict) -> dict:
        cols = list(row)
        binds = [_bind(c, row[c]) for c in cols]
        sql = (
            f"insert into public.chat_conversations ({', '.join(cols)}) "
            f"values ({', '.join(b[0] for b in binds)}) returning *"
        )
        out = self.db.one(sql, tuple(b[1] for b in binds))
        if out is None:
            raise RuntimeError("insert em chat_conversations nao devolveu a linha")
        return _row(out)

    def update_conversation(self, conversation_id: str, fields: dict) -> None:
        if not fields:
            return
        binds = [(c, *_bind(c, v)) for c, v in fields.items()]
        sets = ", ".join(f"{c} = {ph}" for c, ph, _ in binds)
        self.db.query(
            f"update public.chat_conversations set {sets} where id = %s::uuid",
            tuple([b[2] for b in binds] + [conversation_id]),
        )

    def set_title(self, conversation_id: str, title: str) -> None:
        self.db.query(
            "update public.chat_conversations set title = %s where id = %s::uuid and title is null",
            (title, conversation_id),
        )

    def cancel_requested(self, conversation_id: str) -> bool:
        v = self.db.scalar(
            "select cancel_requested_at from public.chat_conversations where id = %s::uuid", (conversation_id,)
        )
        return v is not None

    # -- mensagens ---------------------------------------------------------
    def insert_message(self, row: dict) -> dict:
        cols = list(row)
        binds = [_bind(c, row[c]) for c in cols]
        sql = (
            f"insert into public.chat_messages ({', '.join(cols)}) "
            f"values ({', '.join(b[0] for b in binds)}) returning *"
        )
        out = self.db.one(sql, tuple(b[1] for b in binds))
        if out is None:
            raise RuntimeError("insert em chat_messages nao devolveu a linha")
        return _row(out)

    def update_message(self, message_id: str, fields: dict) -> None:
        if not fields:
            return
        binds = [(c, *_bind(c, v)) for c, v in fields.items()]
        sets = ", ".join(f"{c} = {ph}" for c, ph, _ in binds)
        self.db.query(
            f"update public.chat_messages set {sets} where id = %s::uuid",
            tuple([b[2] for b in binds] + [message_id]),
        )

    def get_message(self, message_id: str) -> Optional[dict]:
        return _row(self.db.one("select * from public.chat_messages where id = %s::uuid", (message_id,)))

    def load_history(self, conversation_id: str) -> list[dict]:
        rows = self.db.query(
            "select * from public.chat_messages where conversation_id = %s::uuid order by created_at asc limit 1000",
            (conversation_id,),
        )
        return [_row(r) for r in rows]

    # -- freios ------------------------------------------------------------
    def count_user_messages_since(self, user_id: str, since_iso: str) -> int:
        n = self.db.scalar(
            "select count(*) from public.chat_messages where user_id = %s::uuid and role = 'user' "
            "and created_at >= %s::timestamptz",
            (user_id, since_iso),
        )
        return int(n or 0)

    def claim_lease(self, user_id: str, message_id: str, seconds: int) -> dict:
        v = self.db.scalar(
            "select public.chat_claim_lease(%s::uuid, %s::uuid, %s)", (user_id, message_id, int(seconds))
        )
        if not isinstance(v, dict):
            raise RuntimeError("chat_claim_lease devolveu payload inesperado")
        return v

    def release_lease(self, user_id: str, message_id: str) -> bool:
        return bool(self.db.scalar("select public.chat_release_lease(%s::uuid, %s::uuid)", (user_id, message_id)))

    def get_lease(self, user_id: str) -> Optional[dict]:
        return _row(self.db.one("select * from public.chat_user_leases where user_id = %s::uuid", (user_id,)))


class _TranscriptsQuery:
    """So o que `tools._fetch_transcripts_sync` e `chat/media.py` usam: select + in_ + eq."""

    def __init__(self, db: LabDb, sql: str = "select user_id, ad_name, full_text, timestamped_text from public.ad_transcriptions"):
        self.db, self.sql = db, sql
        self._filters: list[tuple[str, str, Any]] = []

    def select(self, *_a, **_k) -> "_TranscriptsQuery":
        return self

    def in_(self, col: str, values: list) -> "_TranscriptsQuery":
        self._filters.append(("in", col, list(values)))
        return self

    def eq(self, col: str, value: Any) -> "_TranscriptsQuery":
        self._filters.append(("eq", col, value))
        return self

    def limit(self, *_a, **_k) -> "_TranscriptsQuery":
        return self

    def execute(self) -> _Res:
        where, params = [], []
        for kind, col, value in self._filters:
            if kind == "in":
                if not value:
                    return _Res([])
                cast = "::uuid[]" if col == "user_id" else ""
                where.append(f"{col} = any(%s{cast})")
                params.append(list(value))
            else:
                where.append(f"{col} = %s")
                params.append(value)
        sql = self.sql
        if where:
            sql += " where " + " and ".join(where)
        return _Res([_row(r) for r in self.db.query(sql, tuple(params))])


class _PrefsQuery:
    """So o que `criteria.load_criteria` usa: o criterio de validacao de um usuario."""

    def __init__(self, db: LabDb):
        self.db = db
        self.user_id: Optional[str] = None

    def select(self, *_a, **_k) -> "_PrefsQuery":
        return self

    def eq(self, col: str, value: Any) -> "_PrefsQuery":
        if col == "user_id":
            self.user_id = str(value)
        return self

    def limit(self, *_a, **_k) -> "_PrefsQuery":
        return self

    def execute(self) -> _Res:
        if not self.user_id:
            return _Res([])
        rows = self.db.query("select validation_criteria from public.user_preferences where user_id = %s::uuid",
                             (self.user_id,))
        return _Res([_row(r) for r in rows])


class _Rpc:
    def __init__(self, db: LabDb, name: str, params: dict):
        self.db, self.name, self.params = db, name, params or {}

    def execute(self) -> _Res:
        p = self.params
        if self.name == "chat_open_scope":
            v = self.db.scalar(
                "select public.chat_open_scope(%s::uuid, %s::uuid[], %s, %s)",
                (p["p_actor_id"], list(p["p_pack_ids"]), p.get("p_action_key"), int(p.get("p_ttl_seconds") or 300)),
            )
            return _Res(v)
        if self.name == "chat_close_scope":
            self.db.query("select public.chat_close_scope(%s::uuid)", (p["p_token"],))
            return _Res(None)
        if self.name == "chat_claim_lease":
            return _Res(self.db.scalar(
                "select public.chat_claim_lease(%s::uuid, %s::uuid, %s)",
                (p["p_user_id"], p["p_message_id"], int(p.get("p_seconds") or 180)),
            ))
        if self.name == "chat_release_lease":
            return _Res(self.db.scalar(
                "select public.chat_release_lease(%s::uuid, %s::uuid)", (p["p_user_id"], p["p_message_id"])
            ))
        if self.name == "detect_pack_conflicts":
            rows = self.db.query(
                "select * from public.detect_pack_conflicts(%s::uuid[], %s::uuid)",
                (list(p["p_pack_ids"]), p["p_actor_id"]),
            )
            return _Res([_row(r) for r in rows])
        raise NotImplementedError(f"RPC nao mapeada no atalho do laboratorio: {self.name}")


class LabSb:
    """Substitui o cliente service_role nas partes que o chat usa."""

    def __init__(self, db: Optional[LabDb] = None):
        self.db = db or LabDb()

    def rpc(self, name: str, params: Optional[dict] = None) -> _Rpc:
        return _Rpc(self.db, name, params or {})

    def table(self, name: str) -> Any:
        if name == "ad_transcriptions":
            return _TranscriptsQuery(self.db)
        if name == "ads":  # miniaturas (chat/media.py)
            return _TranscriptsQuery(self.db, "select ad_id, thumb_storage_path from public.ads")
        if name == "user_preferences":
            return _PrefsQuery(self.db)
        raise NotImplementedError(f"Tabela nao mapeada no atalho do laboratorio: {name}")


def install(module: Any) -> tuple[LabChatStore, LabSb]:
    """Aponta `app.routes.chat` para o laboratorio (monkeypatch, so em dev)."""
    assert_sandbox_is_lab()
    store, sb = LabChatStore(), LabSb()
    module.get_store = lambda: store
    module.get_supabase_service = lambda: sb
    return store, sb


def list_lab_packs(user_id: Optional[str] = None, limit: int = 10) -> list[dict]:
    """Packs COM dado no rollup do lab — os unicos que o chat consegue analisar."""
    db = LabDb()
    where = "where p.user_id = %s::uuid" if user_id else ""
    params = (user_id, int(limit)) if user_id else (int(limit),)
    return db.query(
        f"""
        select p.user_id::text, p.id::text as pack_id, p.name, p.date_start, p.date_stop,
               count(*) as linhas, round(sum(d.spend)::numeric, 2) as gasto,
               coalesce(p.conversion_types[1], '') as evento
        from public.packs p
        join public.ad_performance_daily d on d.pack_id = p.id and d.user_id = p.user_id
        {where}
        group by p.user_id, p.id, p.name, p.date_start, p.date_stop, p.conversion_types
        order by count(*) desc limit %s
        """,
        params,
    )
