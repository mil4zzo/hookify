"""MCP do Hookify: a porta (`POST /mcp`) e os tokens pessoais (`/mcp/tokens`).

O token é a credencial do conector do cliente (claude.ai, Claude Desktop/Code, Cursor):
`Authorization: Bearer hkf_...`. Guardamos só o sha256; o texto aparece uma vez, na criação.
O protocolo e as ferramentas moram em services/chat/mcp.py.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from app.core import config
from app.core.auth import get_current_user
from app.core.supabase_client import get_supabase_service
from app.core.supabase_retry import with_postgrest_retry
from app.services.chat import mcp

router = APIRouter(tags=["mcp"])
logger = logging.getLogger(__name__)

TOKEN_PREFIX = "hkf_"
MAX_ACTIVE_TOKENS = 10
LAST_USED_EVERY = timedelta(hours=1)    # não grava "último uso" a cada chamada


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _resolve_token(sb: Any, authorization: Optional[str]) -> dict:
    raw = (authorization or "")[7:].strip() if (authorization or "").startswith("Bearer ") else ""
    if not raw.startswith(TOKEN_PREFIX):
        raise HTTPException(401, "Token do Hookify ausente. Gere um em Configurações > Conectar ao Claude.")
    res = with_postgrest_retry(
        "mcp:token",
        lambda: sb.table("mcp_tokens").select("id,user_id,last_used_at,revoked_at")
        .eq("token_hash", hash_token(raw)).limit(1).execute(),
    )
    row = (res.data or [None])[0]
    if not row or row.get("revoked_at"):
        raise HTTPException(401, "Token do Hookify inválido ou revogado.")
    last = row.get("last_used_at")
    now = datetime.now(timezone.utc)
    if not last or now - datetime.fromisoformat(str(last).replace("Z", "+00:00")) > LAST_USED_EVERY:
        try:
            sb.table("mcp_tokens").update({"last_used_at": now.isoformat()}).eq("id", row["id"]).execute()
        except Exception as exc:  # noqa: BLE001 — "último uso" não derruba a chamada
            logger.warning("[mcp] falha ao gravar last_used_at: %s", type(exc).__name__)
    return row


@router.post("/mcp")
async def mcp_endpoint(request: Request, authorization: Optional[str] = Header(default=None)):
    if not config.CHAT_ENABLED:
        raise HTTPException(503, "O Hookify está em manutenção.")
    sb = get_supabase_service()
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse(mcp._err(None, -32700, "Parse error"), status_code=400)
    try:
        tok = await asyncio.to_thread(_resolve_token, sb, authorization)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        # Supabase lento (ReadTimeout, 10/12): erro JSON-RPC que o modelo lê, não um 500 sem corpo.
        logger.warning("[mcp] token não resolvido: %s", type(exc).__name__)
        msgs = body if isinstance(body, list) else [body]
        out = [mcp._err(m.get("id") if isinstance(m, dict) else None, -32603,
                        "Hookify temporariamente indisponível. Tente de novo em alguns segundos.") for m in msgs]
        return JSONResponse(out if isinstance(body, list) else out[0], status_code=503, headers={"Retry-After": "5"})
    ctx = {"sb": sb, "user_id": str(tok["user_id"]), "token_id": str(tok["id"])}
    if isinstance(body, list):       # lote (protocolo 2025-03-26)
        out = [r for r in [await mcp.handle(m, **ctx) for m in body] if r is not None]
        return JSONResponse(out) if out else Response(status_code=202)
    reply = await mcp.handle(body, **ctx)
    return JSONResponse(reply) if reply is not None else Response(status_code=202)


@router.get("/mcp")
def mcp_no_stream():
    # Sem stream iniciado pelo servidor: o cliente fica só no POST.
    return Response(status_code=405, headers={"Allow": "POST"})


# ---------------------------------------------------------------------------
# Tokens (tela de Configurações, com o login normal)
# ---------------------------------------------------------------------------
class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)


def _public(row: dict) -> dict:
    return {k: row.get(k) for k in ("id", "name", "prefix", "created_at", "last_used_at")}


def _active_tokens(sb: Any, user_id: str) -> list[dict]:
    return with_postgrest_retry(
        "mcp:list_tokens",
        lambda: sb.table("mcp_tokens").select("id,name,prefix,created_at,last_used_at")
        .eq("user_id", user_id).is_("revoked_at", "null").order("created_at", desc=True).execute(),
    ).data or []


@router.get("/mcp/tokens")
def list_tokens(user: Dict[str, Any] = Depends(get_current_user)):
    sb = get_supabase_service()
    user_id = user["user_id"]
    return {"tokens": [_public(r) for r in _active_tokens(sb, user_id)],
            "calls_today": mcp.calls_today(sb, user_id), "daily_quota": mcp.DAILY_CALL_QUOTA}


@router.post("/mcp/tokens", status_code=201)
def create_token(body: TokenCreate, user: Dict[str, Any] = Depends(get_current_user)):
    sb = get_supabase_service()
    user_id = user["user_id"]
    if len(_active_tokens(sb, user_id)) >= MAX_ACTIVE_TOKENS:
        raise HTTPException(409, f"Você já tem {MAX_ACTIVE_TOKENS} tokens ativos. Revogue um antes de criar outro.")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = sb.table("mcp_tokens").insert({
        "user_id": user_id, "name": body.name.strip(), "token_hash": hash_token(token), "prefix": token[:12],
    }).execute().data[0]
    return {"token": token, **_public(row)}


@router.delete("/mcp/tokens/{token_id}", status_code=204)
def revoke_token(token_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    try:
        uuid.UUID(token_id)
    except ValueError:
        raise HTTPException(404, "Token não encontrado.") from None
    sb = get_supabase_service()
    res = sb.table("mcp_tokens").update({"revoked_at": datetime.now(timezone.utc).isoformat()}) \
        .eq("id", token_id).eq("user_id", user["user_id"]).is_("revoked_at", "null").execute()
    if not res.data:
        raise HTTPException(404, "Token não encontrado.")
    return Response(status_code=204)
