"""Rotas do Chat Analista (design 6.4/6.5, passo 5 do plano).

Transporte = job + polling (dec. 14): POST da mensagem passa pelos freios,
grava a pergunta e a linha `pending` do assistente, faz o claim do lease e
devolve 202 — o loop (agent_loop.run_message) roda numa task em background
deste worker e grava progresso/desfecho no banco a cada volta. O cliente faz
polling em GET .../messages/{id}. Cancelar = `cancel_requested_at` na conversa
(lido entre voltas em qualquer worker) + cancel() da task se ela e deste worker.

Verdade lida (dec. 13/21): uma linha `pending` cujo lease do usuario nao aponta
mais para ela, ou ja venceu, e orfa (worker morto, deploy) — quem LE marca
`failed`. Nao existe `running` sem expiracao.

Ordem dos freios no POST: kill switch (503) -> conversa acessivel (404/409) ->
cota diaria (429) -> lease por usuario (409). Nenhum deles toca a API.

Toda escrita e por service role (RLS so serve leitura ao proprio usuario); a
propriedade da conversa e conferida aqui, pelo user_id do JWT.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core import config
from app.core.auth import get_current_user
from app.core.supabase_client import get_supabase_service
from app.services.chat import brakes, scope as scope_mod
from app.services.chat.agent_loop import MessageJob, run_message
from app.services.chat.llm_client import LLMClient, build_llm_client
from app.services.chat.store import ChatStore, SupabaseChatStore, now_iso

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])

MAX_PACKS_PER_CONVERSATION = config.CHAT_MAX_PACKS
# Titulo escrito a mao: um pouco mais folgado que o do modelo (60), que e curto de
# proposito. A lista corta o que nao couber.
MAX_TITLE_CHARS = 80
# Comentario do feedback: o mesmo teto do CHECK da migration 177.
MAX_FEEDBACK_CHARS = 2000
MAX_MESSAGE_CHARS = 4000
CONVERSATION_LIST_LIMIT = 50

# Tasks em execucao NESTE worker (message_id -> task). So para cancelar rapido e
# para a task nao ser coletada; a verdade esta no banco (lease + linha pending).
_tasks: Dict[str, "asyncio.Task[Any]"] = {}


def get_store() -> ChatStore:
    return SupabaseChatStore(get_supabase_service())


def get_llm(model: Optional[str] = None) -> LLMClient:
    return build_llm_client(model)


def require_chat_enabled() -> None:
    """Kill switch como DEPENDENCIA: responde 503 antes da validacao do corpo e
    de qualquer ida ao banco. So /status fica fora (ele e quem diz 'desligado')."""
    try:
        brakes.ensure_enabled()
    except brakes.ChatBrake as exc:
        raise _brake(exc)


ENABLED = [Depends(require_chat_enabled)]


# ---------------------------------------------------------------------------
# Modelos
# ---------------------------------------------------------------------------
class ConversationCreate(BaseModel):
    # Teto TECNICO aqui (payload absurdo); o teto de PRODUTO (MAX_PACKS_PER_CONVERSATION)
    # e checado dentro de create_conversation, com mensagem legivel — o max_length do
    # Pydantic rejeita ANTES da funcao rodar, com o corpo generico do FastAPI
    # ({"detail": [{"type": "too_long", ...}]}), que o parseChatError do frontend nao
    # reconhece (so entende {"code", "detail"}) e cai no "Nao consegui enviar agora"
    # sem dizer o motivo. Visto em 22/09 com 42 packs selecionados no topbar.
    pack_ids: List[str] = Field(min_length=1, max_length=200)
    action_type: Optional[str] = Field(default=None, max_length=200)
    focus_date_start: date
    focus_date_stop: date


class ConversationPatch(BaseModel):
    action_type: Optional[str] = Field(default=None, max_length=200)
    # Renomear na mao. Campo AUSENTE nao e campo NULO: quem troca o evento nao manda
    # titulo e quem renomeia nao manda evento — por isso a rota olha `model_fields_set`
    # e nao o valor. Sem isso, renomear apagaria o evento da conversa.
    title: Optional[str] = Field(default=None, max_length=MAX_TITLE_CHARS)


class FeedbackBody(BaseModel):
    """👍 (1) / 👎 (-1) e comentario. `rating` None com texto None limpa o feedback.
    Teto TECNICO aqui; o de PRODUTO (MAX_FEEDBACK_CHARS) e checado na rota, com
    mensagem legivel — o 422 cru do Pydantic cai no "Nao consegui" generico do front."""
    rating: Optional[int] = None
    text: Optional[str] = Field(default=None, max_length=20_000)


class MessageCreate(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    # Modelo escolhido no seletor do drawer; None = CHAT_DEFAULT_MODEL. So entra o que
    # esta em CHAT_MODELS (a lista vem em /chat/status).
    model: Optional[str] = Field(default=None, max_length=100)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _brake(exc: brakes.ChatBrake) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.as_payload())


def _error(status: int, code: str, detail: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "detail": detail, **extra})


def _own_conversation(store: ChatStore, user_id: str, conversation_id: str) -> dict:
    conv = store.get_conversation(conversation_id)
    if not conv or str(conv.get("user_id")) != str(user_id) or conv.get("archived_at"):
        raise _error(404, "chat_conversation_not_found", "Conversa nao encontrada.")
    return conv


def _parse_ts(v: Any) -> Optional[datetime]:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def is_orphan(message: dict, lease: Optional[dict], now: Optional[datetime] = None) -> bool:
    """`pending` sem lease vivo apontando para ela = worker morreu no meio."""
    if message.get("role") != "assistant" or message.get("status") != "pending":
        return False
    if not lease or str(lease.get("message_id")) != str(message.get("id")):
        return True
    busy_until = _parse_ts(lease.get("busy_until"))
    return busy_until is None or busy_until <= (now or datetime.now(timezone.utc))


def _reconcile_orphans(store: ChatStore, user_id: str, messages: List[dict]) -> List[dict]:
    """Marca `failed` (motivo `orphan`) toda pending orfa e devolve as linhas ja corrigidas."""
    if not any(m.get("status") == "pending" for m in messages):
        return messages
    lease = store.get_lease(user_id)
    out: List[dict] = []
    for m in messages:
        if is_orphan(m, lease):
            fields = {"status": "failed", "failure_reason": "orphan", "completed_at": now_iso()}
            try:
                store.update_message(str(m["id"]), fields)
            except Exception:  # noqa: BLE001 — a leitura nao pode cair por causa do write-through
                logger.exception("[chat] falha ao marcar orfa %s", m.get("id"))
            m = {**m, **fields}
        out.append(m)
    return out


def _public_message(m: dict) -> dict:
    return {
        "id": m.get("id"),
        "conversation_id": m.get("conversation_id"),
        "role": m.get("role"),
        "content": m.get("content"),
        "status": m.get("status"),
        "failure_reason": m.get("failure_reason"),
        "progress": m.get("progress") or [],
        "tool_calls": m.get("tool_calls") or [],
        "usage": m.get("usage"),
        "action_type": m.get("action_type"),
        "created_at": m.get("created_at"),
        "completed_at": m.get("completed_at"),
        "feedback_rating": m.get("feedback_rating"),
        "feedback_text": m.get("feedback_text"),
    }


def _public_conversation(c: dict) -> dict:
    return {
        "id": c.get("id"),
        "title": c.get("title"),
        "pack_ids": c.get("pack_ids") or [],
        "action_type": c.get("action_type"),
        "focus_date_start": c.get("focus_date_start"),
        "focus_date_stop": c.get("focus_date_stop"),
        "status": c.get("status") or "active",
        "cancel_requested_at": c.get("cancel_requested_at"),
        "created_at": c.get("created_at"),
        "updated_at": c.get("updated_at"),
    }


def _busy_payload(store: ChatStore, lease: Optional[dict]) -> Optional[dict]:
    """A mensagem em execucao do usuario (para o 409 e o /status apontarem a conversa)."""
    if not lease:
        return None
    busy_until = _parse_ts(lease.get("busy_until"))
    if busy_until is None or busy_until <= datetime.now(timezone.utc):
        return None
    msg = store.get_message(str(lease.get("message_id"))) if lease.get("message_id") else None
    return {
        "message_id": lease.get("message_id"),
        "conversation_id": msg.get("conversation_id") if msg else None,
        "busy_until": lease.get("busy_until"),
    }


# ---------------------------------------------------------------------------
# Rotas
# ---------------------------------------------------------------------------
@router.get("/status")
def chat_status(user: Dict[str, Any] = Depends(get_current_user)):
    """Kill switch, cota do dia e se ha mensagem em execucao — para o drawer abrir sabendo."""
    if not config.CHAT_ENABLED:
        return {"enabled": False, "quota": None, "busy": None, **_limits_payload()}
    store = get_store()
    return {
        "enabled": True,
        "quota": brakes.quota_status(store, user["user_id"]),
        "busy": _busy_payload(store, store.get_lease(user["user_id"])),
        **_limits_payload(),
    }


def _limits_payload() -> dict:
    """O que a tela precisa saber para nao pedir o que o backend recusa."""
    return {
        "max_packs": MAX_PACKS_PER_CONVERSATION,
        "models": [{"id": m, "label": config.CHAT_MODEL_CATALOG[m]["label"]} for m in config.CHAT_MODELS],
        "default_model": config.CHAT_DEFAULT_MODEL,
    }


@router.get("/conversations", dependencies=ENABLED)
def list_conversations(user: Dict[str, Any] = Depends(get_current_user)):
    store = get_store()
    rows = store.list_conversations(user["user_id"], CONVERSATION_LIST_LIMIT)
    return {"conversations": [_public_conversation(c) for c in rows]}


@router.post("/conversations", status_code=201, dependencies=ENABLED)
def create_conversation(body: ConversationCreate, user: Dict[str, Any] = Depends(get_current_user)):
    if body.focus_date_stop < body.focus_date_start:
        raise _error(422, "chat_bad_period", "Periodo invalido: fim antes do inicio.")
    ids: List[str] = []
    for p in body.pack_ids:
        s = str(p or "").strip()
        if s and s not in ids:
            ids.append(s)
    if not ids:
        raise _error(422, "chat_no_packs", "Selecione ao menos um pack.")
    if len(ids) > MAX_PACKS_PER_CONVERSATION:
        raise _error(422, "chat_too_many_packs",
                     f"Selecione no maximo {MAX_PACKS_PER_CONVERSATION} packs para conversar.",
                     max_packs=MAX_PACKS_PER_CONVERSATION)
    sb = get_supabase_service()
    user_id = user["user_id"]
    # packs sobrepostos: o Manager recusa selecionar; aqui tambem (146)
    conflicts = scope_mod.find_pack_conflicts(sb, user_id, ids)
    if conflicts:
        raise _error(409, "chat_pack_conflict",
                     "Estes packs compartilham anuncios no mesmo dia; o chat somaria o mesmo gasto duas vezes.",
                     pairs=[list(p) for p in conflicts])
    # acesso e nomes: a mesma RPC do loop, aberta e fechada na hora
    sc = scope_mod.open_scope(sb, user_id, ids, body.action_type, 30)
    scope_mod.close_scope(sb, sc.token)
    if sc.is_empty or sc.missing_pack_ids:
        raise _error(404, "chat_pack_unavailable", "Um ou mais packs nao estao acessiveis para voce.",
                     missing_pack_ids=sc.missing_pack_ids)
    store = get_store()
    row = store.insert_conversation({
        "user_id": user_id,
        "pack_ids": [p.pack_id for p in sc.packs],
        "action_type": (body.action_type or "").strip() or None,
        "focus_date_start": body.focus_date_start.isoformat(),
        "focus_date_stop": body.focus_date_stop.isoformat(),
    })
    return {"conversation": _public_conversation(row),
            "packs": [{"pack_id": p.pack_id, "name": p.name, "role": p.role} for p in sc.packs]}


@router.get("/conversations/{conversation_id}", dependencies=ENABLED)
def get_conversation(conversation_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    store = get_store()
    conv = _own_conversation(store, user["user_id"], conversation_id)
    return {"conversation": _public_conversation(conv)}


@router.patch("/conversations/{conversation_id}", dependencies=ENABLED)
def patch_conversation(conversation_id: str, body: ConversationPatch, user: Dict[str, Any] = Depends(get_current_user)):
    """Troca do evento de conversao com a conversa aberta (6.5): grava e deixa uma
    linha de sistema no historico para o modelo e o usuario verem a virada."""
    store = get_store()
    conv = _own_conversation(store, user["user_id"], conversation_id)
    enviados = body.model_fields_set

    if "title" in enviados:
        novo_titulo = (body.title or "").strip()
        if not novo_titulo:
            raise _error(422, "chat_bad_title", "O titulo nao pode ficar vazio.")
        if novo_titulo != (conv.get("title") or ""):
            store.update_conversation(conversation_id, {"title": novo_titulo})
            conv = {**conv, "title": novo_titulo}

    if "action_type" in enviados:
        new_key = (body.action_type or "").strip() or None
        if new_key != (conv.get("action_type") or None):
            store.update_conversation(conversation_id, {"action_type": new_key})
            label = new_key.split(":", 1)[-1] if new_key else None
            store.insert_message({
                "conversation_id": conversation_id, "user_id": user["user_id"], "role": "system",
                "content": f"Evento de conversao agora: {label}" if label else "Sem evento de conversao selecionado",
                "status": "complete", "action_type": new_key,
            })
            conv = {**conv, "action_type": new_key}

    return {"conversation": _public_conversation(conv)}


@router.get("/conversations/{conversation_id}/messages", dependencies=ENABLED)
def list_messages(conversation_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    store = get_store()
    conv = _own_conversation(store, user["user_id"], conversation_id)
    rows = _reconcile_orphans(store, user["user_id"], store.load_history(conversation_id))
    return {"conversation": _public_conversation(conv), "messages": [_public_message(m) for m in rows]}


@router.get("/conversations/{conversation_id}/messages/{message_id}", dependencies=ENABLED)
def get_message(conversation_id: str, message_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    """Polling. `pending` orfa vira `failed` aqui mesmo."""
    store = get_store()
    _own_conversation(store, user["user_id"], conversation_id)
    msg = store.get_message(message_id)
    if not msg or str(msg.get("conversation_id")) != str(conversation_id):
        raise _error(404, "chat_message_not_found", "Mensagem nao encontrada.")
    msg = _reconcile_orphans(store, user["user_id"], [msg])[0]
    return {"message": _public_message(msg)}


@router.post("/conversations/{conversation_id}/messages", status_code=202, dependencies=ENABLED)
async def send_message(conversation_id: str, body: MessageCreate, user: Dict[str, Any] = Depends(get_current_user)):
    user_id = user["user_id"]
    model = (body.model or "").strip() or config.CHAT_DEFAULT_MODEL
    if model not in config.CHAT_MODELS:
        raise _error(422, "chat_bad_model", "Esse modelo nao esta disponivel.", models=config.CHAT_MODELS)
    store = get_store()
    conv = await asyncio.to_thread(_own_conversation, store, user_id, conversation_id)
    if conv.get("status") == "pack_unavailable":
        raise _error(409, "chat_pack_unavailable", "Um pack desta conversa nao esta mais acessivel; abra uma conversa nova.")
    try:
        quota = await asyncio.to_thread(brakes.check_quota, store, user_id)
    except brakes.ChatBrake as exc:
        raise _brake(exc)
    # o cliente da API nasce ANTES do claim: sem chave configurada, 503 e nada gravado
    try:
        llm = get_llm(model)
    except Exception as exc:  # noqa: BLE001
        logger.error("[chat] cliente do modelo %s indisponivel: %s", model, exc)
        raise _error(503, "chat_unavailable", "O chat esta indisponivel neste ambiente.")
    assistant_id = str(uuid.uuid4())
    try:
        await asyncio.to_thread(brakes.claim_lease, store, user_id, assistant_id)
    except brakes.LeaseBusy as exc:
        payload = exc.as_payload()
        busy = await asyncio.to_thread(_busy_payload, store, {"message_id": payload.get("message_id"), "busy_until": payload.get("busy_until")})
        if busy:
            payload["conversation_id"] = busy.get("conversation_id")
        raise HTTPException(status_code=exc.status_code, detail=payload)
    text = body.text.strip()
    try:
        await asyncio.to_thread(store.update_conversation, conversation_id, {"cancel_requested_at": None})
        user_row = await asyncio.to_thread(store.insert_message, {
            "conversation_id": conversation_id, "user_id": user_id, "role": "user",
            "content": text, "status": "complete", "action_type": conv.get("action_type"),
        })
        assistant_row = await asyncio.to_thread(store.insert_message, {
            "id": assistant_id, "conversation_id": conversation_id, "user_id": user_id, "role": "assistant",
            "content": None, "status": "pending", "action_type": conv.get("action_type"),
        })
    except Exception:
        await asyncio.to_thread(brakes.release_lease, store, user_id, assistant_id)
        logger.exception("[chat] falha ao gravar a mensagem")
        raise _error(503, "chat_unavailable", "Nao consegui gravar a pergunta agora.")
    job = MessageJob(
        user_id=user_id, conversation_id=conversation_id, message_id=assistant_id, user_text=text,
        pack_ids=[str(p) for p in (conv.get("pack_ids") or [])],
        action_type=conv.get("action_type"),
        focus_start=date.fromisoformat(str(conv["focus_date_start"])[:10]),
        focus_stop=date.fromisoformat(str(conv["focus_date_stop"])[:10]),
        needs_title=not conv.get("title"),
        model=model,
    )
    task = asyncio.create_task(run_message(job, llm=llm, store=store, sb=get_supabase_service()))
    _tasks[assistant_id] = task
    task.add_done_callback(lambda t, mid=assistant_id: _tasks.pop(mid, None))
    quota = {**quota, "used": quota["used"] + 1}
    return JSONResponse(status_code=202, content={
        "conversation_id": conversation_id,
        "user_message": _public_message(user_row),
        "assistant_message": _public_message(assistant_row),
        "quota": quota,
    })


# Feedback so em resposta que TERMINOU: a pendente ainda vai mudar, e a cancelada foi
# interrompida por quem avaliaria.
_FEEDBACK_STATUSES = ("complete", "partial", "failed")


@router.put("/conversations/{conversation_id}/messages/{message_id}/feedback", dependencies=ENABLED)
def set_feedback(conversation_id: str, message_id: str, body: FeedbackBody, user: Dict[str, Any] = Depends(get_current_user)):
    """Grava (ou limpa) o 👍/👎 e o comentario de UMA resposta. Fase de teste interno:
    o insumo para ajustar prompt, dicionario e ferramentas (relatorio em
    backend/scripts/chat_feedback.sql)."""
    store = get_store()
    _own_conversation(store, user["user_id"], conversation_id)
    msg = store.get_message(message_id)
    if not msg or str(msg.get("conversation_id")) != str(conversation_id):
        raise _error(404, "chat_message_not_found", "Mensagem nao encontrada.")
    if msg.get("role") != "assistant" or msg.get("status") not in _FEEDBACK_STATUSES:
        raise _error(409, "chat_feedback_not_allowed", "So da para avaliar uma resposta que ja terminou.")
    if body.rating not in (None, 1, -1):
        raise _error(422, "chat_bad_feedback", "Avaliacao invalida.")
    text = (body.text or "").strip() or None
    if text and len(text) > MAX_FEEDBACK_CHARS:
        raise _error(422, "chat_bad_feedback", f"O comentario passa de {MAX_FEEDBACK_CHARS} caracteres.")
    vazio = body.rating is None and text is None
    fields = {"feedback_rating": body.rating, "feedback_text": text, "feedback_at": None if vazio else now_iso()}
    store.update_message(message_id, fields)
    return {"message": _public_message({**msg, **fields})}


@router.post("/conversations/{conversation_id}/messages/{message_id}/cancel", status_code=202, dependencies=ENABLED)
def cancel_message(conversation_id: str, message_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    store = get_store()
    _own_conversation(store, user["user_id"], conversation_id)
    msg = store.get_message(message_id)
    if not msg or str(msg.get("conversation_id")) != str(conversation_id):
        raise _error(404, "chat_message_not_found", "Mensagem nao encontrada.")
    if msg.get("status") != "pending":
        return JSONResponse(status_code=200, content={"status": msg.get("status"), "cancelling": False})
    # flag no banco: vale para o worker que estiver com a task (cooperativo, entre voltas)
    store.update_conversation(conversation_id, {"cancel_requested_at": now_iso()})
    task = _tasks.get(message_id)
    if task is not None and not task.done():
        task.cancel()   # este worker: para na hora; o cleanup blindado grava `cancelled`
    return JSONResponse(status_code=202, content={"status": "pending", "cancelling": True})
