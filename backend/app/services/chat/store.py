"""Persistencia do Chat Analista (design 6.5): conversas, mensagens e lease.

Tudo passa pelo cliente service role (PostgREST, sincrono): o loop do agente
chama por `asyncio.to_thread`. A interface `ChatStore` existe para o loop e os
freios serem testados com um store em memoria — o `SupabaseChatStore` e a
traducao 1:1 para tabelas/RPCs da migration 150 e nao tem logica.

Toda escrita de linha e do backend; a RLS so serve leitura ao proprio usuario.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional, Protocol

from app.core.supabase_retry import with_postgrest_retry

logger = logging.getLogger(__name__)

# feedback_*: migration 177 — aplicar ANTES deste codigo (PostgREST recusa coluna que nao existe)
MESSAGE_FIELDS = ("id, conversation_id, user_id, role, content, status, failure_reason, progress, tool_calls, usage, "
                  "action_type, created_at, completed_at, feedback_rating, feedback_text, feedback_at")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChatStore(Protocol):
    def get_conversation(self, conversation_id: str) -> Optional[dict]: ...
    def list_conversations(self, user_id: str, limit: int = 50) -> list[dict]: ...
    def insert_conversation(self, row: dict) -> dict: ...
    def update_conversation(self, conversation_id: str, fields: dict) -> None: ...
    def set_title(self, conversation_id: str, title: str) -> None: ...
    def cancel_requested(self, conversation_id: str) -> bool: ...
    def insert_message(self, row: dict) -> dict: ...
    def update_message(self, message_id: str, fields: dict) -> None: ...
    def get_message(self, message_id: str) -> Optional[dict]: ...
    def load_history(self, conversation_id: str) -> list[dict]: ...
    def count_user_messages_since(self, user_id: str, since_iso: str) -> int: ...
    def claim_lease(self, user_id: str, message_id: str, seconds: int) -> dict: ...
    def release_lease(self, user_id: str, message_id: str) -> bool: ...
    def get_lease(self, user_id: str) -> Optional[dict]: ...


class SupabaseChatStore:
    def __init__(self, sb: Any):
        self.sb = sb

    # -- conversas ---------------------------------------------------------
    def get_conversation(self, conversation_id: str) -> Optional[dict]:
        res = with_postgrest_retry(
            "chat:get_conversation",
            lambda: self.sb.table("chat_conversations").select("*").eq("id", conversation_id).limit(1).execute(),
        )
        rows = res.data or []
        return rows[0] if rows else None

    def list_conversations(self, user_id: str, limit: int = 50) -> list[dict]:
        res = with_postgrest_retry(
            "chat:list_conversations",
            lambda: self.sb.table("chat_conversations")
            .select("*")
            .eq("user_id", user_id)
            .is_("archived_at", "null")
            .order("updated_at", desc=True)
            .limit(int(limit))
            .execute(),
        )
        return [r for r in (res.data or []) if isinstance(r, dict)]

    def insert_conversation(self, row: dict) -> dict:
        res = with_postgrest_retry(
            "chat:insert_conversation",
            lambda: self.sb.table("chat_conversations").insert(row).execute(),
        )
        rows = res.data or []
        if not rows:
            raise RuntimeError("insert em chat_conversations nao devolveu a linha")
        return rows[0]

    def update_conversation(self, conversation_id: str, fields: dict) -> None:
        with_postgrest_retry(
            "chat:update_conversation",
            lambda: self.sb.table("chat_conversations").update(fields).eq("id", conversation_id).execute(),
        )

    def set_title(self, conversation_id: str, title: str) -> None:
        with_postgrest_retry(
            "chat:set_title",
            lambda: self.sb.table("chat_conversations").update({"title": title}).eq("id", conversation_id).is_("title", "null").execute(),
        )

    def cancel_requested(self, conversation_id: str) -> bool:
        res = with_postgrest_retry(
            "chat:cancel_requested",
            lambda: self.sb.table("chat_conversations").select("cancel_requested_at").eq("id", conversation_id).limit(1).execute(),
        )
        rows = res.data or []
        return bool(rows and rows[0].get("cancel_requested_at"))

    # -- mensagens ---------------------------------------------------------
    def insert_message(self, row: dict) -> dict:
        res = with_postgrest_retry(
            "chat:insert_message",
            lambda: self.sb.table("chat_messages").insert(row).execute(),
        )
        rows = res.data or []
        if not rows:
            raise RuntimeError("insert em chat_messages nao devolveu a linha")
        return rows[0]

    def update_message(self, message_id: str, fields: dict) -> None:
        with_postgrest_retry(
            "chat:update_message",
            lambda: self.sb.table("chat_messages").update(fields).eq("id", message_id).execute(),
        )

    def get_message(self, message_id: str) -> Optional[dict]:
        res = with_postgrest_retry(
            "chat:get_message",
            lambda: self.sb.table("chat_messages").select(MESSAGE_FIELDS).eq("id", message_id).limit(1).execute(),
        )
        rows = res.data or []
        return rows[0] if rows else None

    def load_history(self, conversation_id: str) -> list[dict]:
        res = with_postgrest_retry(
            "chat:load_history",
            lambda: self.sb.table("chat_messages")
            .select(MESSAGE_FIELDS)
            .eq("conversation_id", conversation_id)
            .order("created_at", desc=False)
            .limit(1000)
            .execute(),
        )
        return [r for r in (res.data or []) if isinstance(r, dict)]

    # -- freios ------------------------------------------------------------
    def count_user_messages_since(self, user_id: str, since_iso: str) -> int:
        res = with_postgrest_retry(
            "chat:quota_count",
            lambda: self.sb.table("chat_messages")
            .select("id", count="exact")
            .eq("user_id", user_id)
            .eq("role", "user")
            .gte("created_at", since_iso)
            .limit(1)
            .execute(),
        )
        n = getattr(res, "count", None)
        return int(n) if n is not None else len(res.data or [])

    def claim_lease(self, user_id: str, message_id: str, seconds: int) -> dict:
        res = with_postgrest_retry(
            "chat:claim_lease",
            lambda: self.sb.rpc(
                "chat_claim_lease",
                {"p_user_id": user_id, "p_message_id": message_id, "p_seconds": int(seconds)},
            ).execute(),
        )
        data = res.data
        if isinstance(data, list) and data:
            data = data[0]
        if not isinstance(data, dict):
            raise RuntimeError("chat_claim_lease devolveu payload inesperado")
        return data

    def get_lease(self, user_id: str) -> Optional[dict]:
        res = with_postgrest_retry(
            "chat:get_lease",
            lambda: self.sb.table("chat_user_leases").select("user_id, busy_until, message_id").eq("user_id", user_id).limit(1).execute(),
        )
        rows = res.data or []
        return rows[0] if rows else None

    def release_lease(self, user_id: str, message_id: str) -> bool:
        res = with_postgrest_retry(
            "chat:release_lease",
            lambda: self.sb.rpc("chat_release_lease", {"p_user_id": user_id, "p_message_id": message_id}).execute(),
        )
        data = res.data
        if isinstance(data, list) and data:
            data = data[0]
        return bool(data)
