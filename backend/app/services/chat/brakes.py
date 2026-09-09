"""Freios do Chat Analista (design dec. 29, 6.8) — os que NAO deixam nem comecar.

Ordem na rota (passo 5): kill switch -> cota diaria -> lease do usuario. Cada
um responde antes de qualquer chamada a API (503 / 429 / 409). O orcamento de
tokens e os tetos de volta/tempo/falha vivem no loop (agent_loop.py), porque
so existem depois de comecar.

Cota: conta as PERGUNTAS (linhas role='user') do usuario desde a meia-noite de
CHAT_QUOTA_TIMEZONE. Falha nossa (worker, API) conta tambem na fase interna —
registrado como divida de produto no design (8.4).
"""
from __future__ import annotations

from datetime import datetime, time as dtime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from app.core import config
from app.services.chat.store import ChatStore


class ChatBrake(Exception):
    status_code: int = 400
    code: str = "chat_brake"

    def __init__(self, detail: str, **extra: Any):
        super().__init__(detail)
        self.detail = detail
        self.extra = extra

    def as_payload(self) -> dict:
        return {"code": self.code, "detail": self.detail, **self.extra}


class ChatDisabled(ChatBrake):
    status_code = 503
    code = "chat_disabled"


class QuotaExceeded(ChatBrake):
    status_code = 429
    code = "chat_quota"


class LeaseBusy(ChatBrake):
    status_code = 409
    code = "chat_busy"


def ensure_enabled() -> None:
    if not config.CHAT_ENABLED:
        raise ChatDisabled("O chat esta desligado neste ambiente.")


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(config.CHAT_QUOTA_TIMEZONE)
    except Exception:  # noqa: BLE001 — fuso invalido no env nao pode derrubar o freio
        return ZoneInfo("America/Sao_Paulo")


def quota_window(now: Optional[datetime] = None) -> tuple[datetime, datetime]:
    """(inicio do dia local em UTC, proxima meia-noite local em UTC)."""
    tz = _tz()
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    start = datetime.combine(now.date(), dtime(0, 0), tzinfo=tz)
    end = datetime.combine(now.date() + timedelta(days=1), dtime(0, 0), tzinfo=tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def quota_status(store: ChatStore, user_id: str, now: Optional[datetime] = None) -> dict:
    start, end = quota_window(now)
    used = int(store.count_user_messages_since(user_id, start.isoformat()))
    return {"used": used, "quota": config.CHAT_DAILY_MESSAGE_QUOTA, "resets_at": end.isoformat()}


def check_quota(store: ChatStore, user_id: str, now: Optional[datetime] = None) -> dict:
    st = quota_status(store, user_id, now)
    if st["used"] >= st["quota"]:
        raise QuotaExceeded(
            f"Voce usou as {st['quota']} perguntas de hoje. Volta a meia-noite.",
            used=st["used"], quota=st["quota"], resets_at=st["resets_at"],
        )
    return st


def claim_lease(store: ChatStore, user_id: str, message_id: str, seconds: Optional[int] = None) -> dict:
    """Uma mensagem em execucao por usuario, em qualquer conversa. 409 se ocupado."""
    secs = int(seconds or config.CHAT_MAX_SECONDS)
    res = store.claim_lease(user_id, message_id, secs)
    if not res.get("claimed"):
        raise LeaseBusy(
            "Ja estou respondendo outra pergunta sua. Espere ela terminar (ou pare-a).",
            message_id=res.get("message_id"), busy_until=res.get("busy_until"),
        )
    return res


def release_lease(store: ChatStore, user_id: str, message_id: str) -> bool:
    return bool(store.release_lease(user_id, message_id))
