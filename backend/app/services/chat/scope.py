"""Escopo de uma mensagem do Chat Analista.

O escopo e o que o modelo enxerga NESTA mensagem: os pares (pack, dono) que o
ator pode ler, o evento de conversao ja resolvido em `conversion_keys`, o corte
unico de MQL e a cerca de datas. Ele e re-resolvido A CADA mensagem (dec. 13:
verificacao barata na leitura > invalidacao por evento) e gravado em
chat.query_scopes por um token que o sandbox passa no GUC — as views do schema
`chat` so devolvem o que esta na linha do token.

Regras que espelham a RPC do Manager (v145), para o numero do chat ser o da tela:
  * acesso e dono vem de `resolve_pack_access` (proprio OU compartilhado); pack
    inacessivel simplesmente nao entra — e aparece em `missing_pack_ids` para a
    conversa virar `pack_unavailable`;
  * evento sem prefixo vira `conversion:<evento>` e e procurado em
    `conversion_keys`; chave desconhecida => resultados 0, como na RPC;
  * corte de MQL e UM para a selecao (`resolve_pack_mql_leadscore_min`): packs
    com cortes divergentes => NULL => MQL "indisponivel", nunca 0;
  * cerca = [min(date_start), max(date_stop)] dos packs ACESSIVEIS, lida agora
    (packs com auto_refresh ganham dias novos; dec. 24).

Tudo aqui e sincrono (PostgREST via supabase-py): o loop do agente chama por
asyncio.to_thread.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional, Sequence

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScopePack:
    pack_id: str
    owner_id: str
    role: str            # 'dono' | 'editor' | 'viewer'
    name: str
    date_start: date
    date_stop: date


@dataclass
class ChatScope:
    actor_id: str
    packs: list[ScopePack]
    missing_pack_ids: list[str]
    action_key: Optional[str]      # normalizado ('conversion:x' | 'action:x') ou None
    conv_key_id: Optional[int]
    mql_cut: Optional[float]
    fence_start: Optional[date]
    fence_stop: Optional[date]

    @property
    def pairs(self) -> list[dict[str, str]]:
        return [{"pack_id": p.pack_id, "owner_id": p.owner_id} for p in self.packs]

    @property
    def owners(self) -> list[str]:
        seen: list[str] = []
        for p in self.packs:
            if p.owner_id not in seen:
                seen.append(p.owner_id)
        return seen

    @property
    def is_empty(self) -> bool:
        return not self.packs


def normalize_action_key(raw: Optional[str]) -> Optional[str]:
    """Mesma normalizacao da RPC: sem prefixo => 'conversion:'; vazio => None."""
    key = (raw or "").strip()
    if not key:
        return None
    if key.startswith("conversion:") or key.startswith("action:"):
        return key
    return f"conversion:{key}"


def _to_date(v: Any) -> Optional[date]:
    if v is None or v == "":
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _resolve_conv_key_id(sb: Any, key: Optional[str]) -> Optional[int]:
    if not key:
        return None
    res = sb.table("conversion_keys").select("id").eq("key", key).limit(1).execute()
    rows = res.data or []
    if not rows:
        return None
    try:
        return int(rows[0]["id"])
    except (KeyError, TypeError, ValueError):
        return None


def _resolve_mql_cut(sb: Any, actor_id: str, pack_ids: Sequence[str]) -> Optional[float]:
    """Espelho de routes/analytics._resolve_mql_leadscore_min (nao importa a rota
    para nao inverter a dependencia services -> routes). NULL = indefinido."""
    if not pack_ids:
        return None
    try:
        res = sb.rpc(
            "resolve_pack_mql_leadscore_min",
            {"p_user_id": str(actor_id), "p_pack_ids": [str(p) for p in pack_ids]},
        ).execute()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[chat] corte de MQL nao resolvido: %s", exc)
        return None
    raw = res.data if res else None
    if raw is None:
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def resolve_scope(sb: Any, actor_id: str, pack_ids: Sequence[str], action_type: Optional[str]) -> ChatScope:
    """Resolve o escopo do ator sobre os packs pedidos. `sb` e o cliente service role."""
    cleaned: list[str] = []
    for p in pack_ids or []:
        s = str(p or "").strip()
        if s and s not in cleaned:
            cleaned.append(s)
    if not cleaned:
        return ChatScope(str(actor_id), [], [], normalize_action_key(action_type), None, None, None, None)

    access = sb.rpc("resolve_pack_access", {"p_pack_ids": cleaned, "p_actor_id": str(actor_id)}).execute()
    accessible: dict[str, tuple[str, str]] = {}
    for row in access.data or []:
        if not isinstance(row, dict):
            continue
        pid, owner, role = str(row.get("pack_id") or ""), str(row.get("owner_id") or ""), str(row.get("role") or "")
        if pid and owner:
            accessible[pid] = (owner, role)
    missing = [p for p in cleaned if p not in accessible]

    packs: list[ScopePack] = []
    if accessible:
        rows = (
            sb.table("packs")
            .select("id,user_id,name,date_start,date_stop")
            .in_("id", list(accessible))
            .execute()
        ).data or []
        by_id = {str(r.get("id")): r for r in rows if isinstance(r, dict)}
        for pid in cleaned:
            if pid not in accessible:
                continue
            owner, role = accessible[pid]
            r = by_id.get(pid)
            # o dono que a RPC devolveu e o que vale; a linha de `packs` so confirma
            if not r or str(r.get("user_id")) != owner:
                logger.warning("[chat] pack %s sem linha coerente em packs (dono %s)", pid, owner)
                continue
            ds, de = _to_date(r.get("date_start")), _to_date(r.get("date_stop"))
            if ds is None or de is None:
                continue
            packs.append(ScopePack(pid, owner, role, str(r.get("name") or pid), min(ds, de), max(ds, de)))

    key = normalize_action_key(action_type)
    conv_key_id = _resolve_conv_key_id(sb, key)
    mql_cut = _resolve_mql_cut(sb, actor_id, [p.pack_id for p in packs])
    fence_start = min((p.date_start for p in packs), default=None)
    fence_stop = max((p.date_stop for p in packs), default=None)
    return ChatScope(str(actor_id), packs, missing, key, conv_key_id, mql_cut, fence_start, fence_stop)


def open_scope(sb: Any, scope: ChatScope, ttl_seconds: int) -> str:
    """Grava a linha em chat.query_scopes e devolve o token (uuid)."""
    if scope.is_empty or scope.fence_start is None or scope.fence_stop is None:
        raise ValueError("escopo vazio: nenhum pack acessivel")
    res = sb.rpc(
        "chat_open_scope",
        {
            "p_pairs": scope.pairs,
            "p_conv_key_id": scope.conv_key_id,
            "p_mql_cut": scope.mql_cut,
            "p_fence_start": scope.fence_start.isoformat(),
            "p_fence_stop": scope.fence_stop.isoformat(),
            "p_ttl_seconds": int(ttl_seconds),
        },
    ).execute()
    token = res.data if res else None
    if isinstance(token, list) and token:
        token = token[0]
    if not token or not isinstance(token, str):
        raise RuntimeError("chat_open_scope nao devolveu token")
    return token


def close_scope(sb: Any, token: str) -> None:
    """Apaga a linha. Falha aqui nao e fatal: o sweep do pg_cron pega o orfao."""
    try:
        sb.rpc("chat_close_scope", {"p_token": str(token)}).execute()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[chat] chat_close_scope falhou (sweep cobre): %s", exc)
