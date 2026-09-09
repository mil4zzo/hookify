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

MESSAGE_FIELDS = "id, conversation_id, user_id, role, content, status, failure_reason, progress, tool_calls, usage, action_type, created_at, completed_at"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChatStore(Protocol):
    def get_conversation(self, conversation_id: str) -> Optional[dict]: ...
    def set_title(self, conversation_id: str, title: str) -> None: ...
    def cancel_requested(self, conversation_id: str) -> bool: ...
    def insert_message(self, row: dict) -> dict: ...
    def update_message(self, message_id: str, fields: dict) -> None: ...
    def load_history(self, conversation_id: str) -> list[dict]: ...
    def count_user_messages_since(self, user_id: str, since_iso: str) -> int: ...
    def claim_lease(self, user_id: str, message_id: str, seconds: int) -> dict: ...
    def release_lease(self, user_id: str, message_id: str) -> bool: ...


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

    def load_history(self, conversation_id: str) -> list[dict]:
        res = with_postgrest_retry(
            "chat:load_history",
            lambda: self.sb.table("chat_messages")
            .select("id, role, content, status, tool_calls, created_at")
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

    def release_lease(self, user_id: str, message_id: str) -> bool:
        res = with_postgrest_retry(
            "chat:release_lease",
            lambda: self.sb.rpc("chat_release_lease", {"p_user_id": user_id, "p_message_id": message_id}).execute(),
        )
        data = res.data
        if isinstance(data, list) and data:
            data = data[0]
        return bool(data)
