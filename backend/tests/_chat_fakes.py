# -*- coding: utf-8 -*-
"""Dubles do Chat Analista para a suite sem rede: store em memoria, cliente de
LLM roteirizado e escopo pronto. Compartilhados por test_chat_agent /
test_chat_brakes / test_chat_tools."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from app.services.chat.llm_client import LLMReply, LLMUsage, ToolUse
from app.services.chat.scope import ChatScope, ScopePack

ACTOR = "aaaaaaaa-0000-4000-8000-000000000001"
OWNER = "bbbbbbbb-0000-4000-8000-000000000002"
CONV = "cccccccc-0000-4000-8000-000000000003"
MSG = "dddddddd-0000-4000-8000-000000000004"
PACK = "eeeeeeee-0000-4000-8000-000000000005"
TOKEN = "ffffffff-0000-4000-8000-000000000006"


def make_scope(token: Optional[str] = TOKEN, empty: bool = False) -> ChatScope:
    packs = [] if empty else [ScopePack(PACK, ACTOR, "dono", "Meu pack", date(2026, 7, 1), date(2026, 8, 31))]
    return ChatScope(ACTOR, None if empty else token, packs, [], "conversion:Purchase", 79, 80.0,
                     None if empty else date(2026, 7, 1), None if empty else date(2026, 8, 31))


class FakeStore:
    """ChatStore em memoria. Guarda toda chamada em `calls` para os testes lerem."""

    def __init__(self, *, history: Optional[list[dict]] = None, quota_used: int = 0, lease_busy: bool = False):
        self.calls: list[tuple] = []
        self.history = list(history or [])
        self.quota_used = quota_used
        self.lease_busy = lease_busy
        self.lease: Optional[dict] = None
        self.messages: dict[str, dict] = {}
        self.conversation: dict = {"id": CONV, "user_id": ACTOR, "title": None, "cancel_requested_at": None}
        self.cancel_after_updates: Optional[int] = None   # sinaliza cancel apos N update_message
        self._updates = 0

        self.conversations: dict[str, dict] = {}

    def get_conversation(self, conversation_id):
        self.calls.append(("get_conversation", conversation_id))
        if conversation_id in self.conversations:
            return dict(self.conversations[conversation_id])
        return dict(self.conversation) if conversation_id == self.conversation["id"] else None

    def list_conversations(self, user_id, limit=50):
        self.calls.append(("list_conversations", user_id))
        return [dict(c) for c in self.conversations.values() if c.get("user_id") == user_id and not c.get("archived_at")]

    def insert_conversation(self, row):
        self.calls.append(("insert_conversation", dict(row)))
        cid = row.get("id") or f"c{len(self.conversations) + 1}"
        self.conversations[cid] = {"title": None, "status": "active", "cancel_requested_at": None,
                                   "created_at": "2026-09-09T12:00:00+00:00", "updated_at": "2026-09-09T12:00:00+00:00",
                                   **row, "id": cid}
        return dict(self.conversations[cid])

    def update_conversation(self, conversation_id, fields):
        self.calls.append(("update_conversation", conversation_id, dict(fields)))
        target = self.conversations.get(conversation_id)
        if target is None and conversation_id == self.conversation["id"]:
            target = self.conversation
        if target is not None:
            target.update(fields)

    def get_message(self, message_id):
        self.calls.append(("get_message", message_id))
        m = self.messages.get(message_id)
        return dict(m) if m else None

    def get_lease(self, user_id):
        self.calls.append(("get_lease", user_id))
        if self.lease and self.lease.get("user_id") == user_id:
            return dict(self.lease)
        return None

    def set_title(self, conversation_id, title):
        self.calls.append(("set_title", conversation_id, title))
        self.conversation["title"] = title

    def cancel_requested(self, conversation_id):
        self.calls.append(("cancel_requested", conversation_id))
        return bool(self.conversation.get("cancel_requested_at"))

    def insert_message(self, row):
        self.calls.append(("insert_message", dict(row)))
        rid = row.get("id") or f"m{len(self.messages) + 1}"
        self.messages[rid] = {**row, "id": rid}
        return self.messages[rid]

    def update_message(self, message_id, fields):
        self.calls.append(("update_message", message_id, dict(fields)))
        self.messages.setdefault(message_id, {"id": message_id}).update(fields)
        self._updates += 1
        if self.cancel_after_updates is not None and self._updates >= self.cancel_after_updates:
            self.conversation["cancel_requested_at"] = "2026-09-09T12:00:00+00:00"

    def load_history(self, conversation_id):
        self.calls.append(("load_history", conversation_id))
        return list(self.history) + [dict(m) for m in self.messages.values() if m.get("conversation_id") == conversation_id]

    def count_user_messages_since(self, user_id, since_iso):
        self.calls.append(("count", user_id, since_iso))
        return self.quota_used

    def claim_lease(self, user_id, message_id, seconds):
        self.calls.append(("claim_lease", user_id, message_id, seconds))
        if self.lease_busy:
            return {"claimed": False, "message_id": "other-msg", "busy_until": (datetime.now(timezone.utc) + timedelta(seconds=90)).isoformat()}
        if self.lease and self.lease.get("message_id") != message_id:
            until = datetime.fromisoformat(self.lease["busy_until"]) if self.lease.get("busy_until") else datetime.max.replace(tzinfo=timezone.utc)
            if until > datetime.now(timezone.utc):
                return {"claimed": False, "message_id": self.lease["message_id"], "busy_until": self.lease.get("busy_until")}
        busy_until = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
        self.lease = {"user_id": user_id, "message_id": message_id, "busy_until": busy_until}
        return {"claimed": True, "message_id": message_id, "busy_until": busy_until}

    def release_lease(self, user_id, message_id):
        self.calls.append(("release_lease", user_id, message_id))
        released = self.lease is not None and self.lease["message_id"] == message_id
        if released:
            self.lease = None
        return released

    # helpers
    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


def reply_text(text: str, usage: Optional[LLMUsage] = None, stop: str = "end_turn") -> LLMReply:
    return LLMReply(stop, [text], [], usage or LLMUsage(1000, 100), [{"type": "text", "text": text}])


def reply_tool(name: str, inp: dict, text: str = "", usage: Optional[LLMUsage] = None, tid: str = "tu_1") -> LLMReply:
    content: list[dict] = []
    if text:
        content.append({"type": "text", "text": text})
    content.append({"type": "tool_use", "id": tid, "name": name, "input": inp})
    return LLMReply("tool_use", [text] if text else [], [ToolUse(tid, name, inp)], usage or LLMUsage(1000, 100), content)


class FakeLLM:
    """Devolve as respostas na ordem; a ultima se repete. Grava cada chamada."""

    def __init__(self, replies: list[LLMReply], *, delay: float = 0.0, block: Optional[asyncio.Event] = None,
                 raise_exc: Optional[Exception] = None):
        self.replies = list(replies)
        self.calls: list[dict] = []
        self.delay = delay
        self.block = block
        self.raise_exc = raise_exc

    async def complete(self, *, system, tools, messages, max_tokens, tool_choice=None):
        # copia profunda o suficiente para o teste ver o que foi ENVIADO nesta volta
        import copy

        self.calls.append({"system": system, "tools": tools, "messages": copy.deepcopy(messages),
                           "max_tokens": max_tokens, "tool_choice": tool_choice})
        if self.raise_exc is not None:
            raise self.raise_exc
        if self.block is not None:
            await self.block.wait()
        if self.delay:
            await asyncio.sleep(self.delay)
        i = min(len(self.calls) - 1, len(self.replies) - 1)
        r = self.replies[i]
        # tool_use ids precisam ser unicos por volta
        if r.tool_uses:
            import copy as _c
            r = _c.deepcopy(r)
            for k, u in enumerate(r.tool_uses):
                u.id = f"tu_{len(self.calls)}_{k}"
            for b in r.content:
                if b.get("type") == "tool_use":
                    b["id"] = f"tu_{len(self.calls)}_0"
        return r


class FakeSb:
    """Cliente PostgREST falso so para get_transcripts (table().select()...execute())."""

    def __init__(self, rows: Optional[list[dict]] = None):
        self.rows = rows or []
        self.filters: list[tuple] = []

    def table(self, name):
        self.filters.append(("table", name))
        return self

    def __getattr__(self, name):
        def _f(*a, **k):
            self.filters.append((name, a, k))
            return self
        return _f

    def execute(self):
        class _R:
            data = self.rows
        return _R()
