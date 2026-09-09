"""Escopo de uma mensagem do Chat Analista.

O escopo e o que o modelo enxerga NESTA mensagem: os pares (pack, dono) que o
ator pode ler, o evento de conversao ja resolvido em `conversion_keys`, o corte
unico de MQL e a cerca de datas. Ele e re-resolvido A CADA mensagem (dec. 13:
verificacao barata na leitura > invalidacao por evento) e gravado em
chat.query_scopes por um token que o sandbox passa no GUC — as views do schema
`chat` so devolvem o que esta na linha do token.

Quem resolve e o BANCO, nao este modulo: `public.chat_open_scope(ator, packs,
evento)` (migration 150) aplica resolve_pack_access, le as datas atuais dos
packs, normaliza o evento como a RPC do Manager, calcula o corte unico de MQL
(resolve_pack_mql_leadscore_min), grava a linha e devolve tudo num jsonb. Assim
nao existe segunda copia da regra em Python (a revisao de codigo achou tres
copias da regra de MQL no projeto), e nao ha como cunhar token para pack que o
ator nao le — nem por engano do backend.

Este modulo so traduz o jsonb para tipos, e chama close. Tudo sincrono
(PostgREST via supabase-py): o loop do agente chama por asyncio.to_thread.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional, Sequence

from app.core.supabase_retry import with_postgrest_retry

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
    token: Optional[str]           # None quando nenhum pack e acessivel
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


def _to_date(v: Any) -> Optional[date]:
    if v is None or v == "":
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _clean_ids(pack_ids: Sequence[str]) -> list[str]:
    out: list[str] = []
    for p in pack_ids or []:
        s = str(p or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def parse_scope(actor_id: str, payload: Any) -> ChatScope:
    """jsonb de chat_open_scope -> ChatScope. Tolerante a tipos (numeric vem como str)."""
    if not isinstance(payload, dict):
        raise RuntimeError("chat_open_scope devolveu payload inesperado")
    packs: list[ScopePack] = []
    for r in payload.get("packs") or []:
        if not isinstance(r, dict):
            continue
        ds, de = _to_date(r.get("date_start")), _to_date(r.get("date_stop"))
        if not r.get("pack_id") or not r.get("owner_id") or ds is None or de is None:
            continue
        packs.append(ScopePack(
            str(r["pack_id"]), str(r["owner_id"]), str(r.get("role") or ""),
            str(r.get("name") or r["pack_id"]), min(ds, de), max(ds, de),
        ))
    mql = payload.get("mql_cut")
    try:
        mql_f: Optional[float] = None if mql is None else float(mql)
    except (TypeError, ValueError):
        mql_f = None
    conv = payload.get("conv_key_id")
    try:
        conv_i: Optional[int] = None if conv is None else int(conv)
    except (TypeError, ValueError):
        conv_i = None
    token = payload.get("token")
    return ChatScope(
        actor_id=str(actor_id),
        token=str(token) if token else None,
        packs=packs,
        missing_pack_ids=[str(x) for x in (payload.get("missing_pack_ids") or [])],
        action_key=payload.get("action_key") or None,
        conv_key_id=conv_i,
        mql_cut=mql_f,
        fence_start=_to_date(payload.get("fence_start")),
        fence_stop=_to_date(payload.get("fence_stop")),
    )


def open_scope(sb: Any, actor_id: str, pack_ids: Sequence[str], action_type: Optional[str], ttl_seconds: int) -> ChatScope:
    """Resolve e abre o escopo numa ida ao banco. `sb` e o cliente service role.

    Escopo vazio (nenhum pack acessivel) volta com token None — quem chama
    decide (a conversa vira `pack_unavailable`). Nunca cunha token para pack
    que o ator nao le: isso e propriedade da RPC, nao deste codigo.
    """
    cleaned = _clean_ids(pack_ids)
    if not cleaned:
        return ChatScope(str(actor_id), None, [], [], None, None, None, None, None)
    res = with_postgrest_retry(
        "chat:open_scope",
        lambda: sb.rpc(
            "chat_open_scope",
            {
                "p_actor_id": str(actor_id),
                "p_pack_ids": cleaned,
                "p_action_key": (action_type or "").strip() or None,
                "p_ttl_seconds": int(ttl_seconds),
            },
        ).execute(),
    )
    payload = res.data if res else None
    if isinstance(payload, list) and payload:
        payload = payload[0]
    return parse_scope(actor_id, payload)


def close_scope(sb: Any, token: Optional[str]) -> None:
    """Apaga a linha. Falha aqui nao e fatal: o sweep do pg_cron pega o orfao."""
    if not token:
        return
    try:
        with_postgrest_retry("chat:close_scope", lambda: sb.rpc("chat_close_scope", {"p_token": str(token)}).execute())
    except Exception as exc:  # noqa: BLE001
        logger.warning("[chat] chat_close_scope falhou (sweep cobre): %s", exc)


def find_pack_conflicts(sb: Any, actor_id: str, pack_ids: Sequence[str]) -> list[tuple[str, str]]:
    """Pares de packs que compartilham um anuncio-dia (detect_pack_conflicts, 146).

    O Manager recusa selecionar packs sobrepostos; a API do chat recebe pack_ids do
    cliente e precisa recusar tambem — senao `sum(spend)` conta o mesmo dia duas
    vezes e o chat diverge da tela. Chamado na CRIACAO da conversa (custo medido
    da RPC em producao: 1,3–2,4 s), nao por mensagem: os packs da conversa nao
    mudam, e a sobreposicao que aparece depois via auto_refresh e o mesmo
    residual que o Manager aceita (grafo de conflito com cache de 5 min).
    """
    cleaned = _clean_ids(pack_ids)
    if len(cleaned) < 2:
        return []
    res = with_postgrest_retry(
        "chat:pack_conflicts",
        lambda: sb.rpc("detect_pack_conflicts", {"p_pack_ids": cleaned, "p_actor_id": str(actor_id)}).execute(),
    )
    pairs: list[tuple[str, str]] = []
    for row in res.data or []:
        if isinstance(row, dict) and row.get("pack_a") and row.get("pack_b"):
            pairs.append((str(row["pack_a"]), str(row["pack_b"])))
    return pairs
