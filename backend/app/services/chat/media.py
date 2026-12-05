"""Miniatura e transcrição com tempo para os widgets do chat.

Mesmo padrão de get_transcripts: os ad_ids e nomes já passaram pelo sandbox (só voltam os do
escopo da conversa) e a leitura aqui é service role filtrada pelos DONOS do escopo — nunca
por id ou nome que o modelo tenha escrito.

Miniatura só do Storage (`thumb_storage_path`): o `thumbnail_url` da Meta expira e quebra
calado na tela.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Optional

from app.core.supabase_retry import with_postgrest_retry
from app.services.thumbnail_cache import DEFAULT_BUCKET, build_public_storage_url

logger = logging.getLogger(__name__)

MAX_SEGMENTS = 60
_SENTENCE_END = re.compile(r"[.!?…]$")
_MAX_WORDS = 18   # fala sem pontuação ainda vira linhas legíveis


async def thumbnails(sb: Any, owners: list[str], ad_ids: list[str]) -> dict[str, str]:
    """{ad_id: URL pública do Storage}. Falha ou sem miniatura: o id fica de fora."""
    if not owners or not ad_ids:
        return {}

    def _fetch() -> list[dict]:
        res = with_postgrest_retry(
            "chat:thumbnails",
            lambda: sb.table("ads").select("ad_id, thumb_storage_path")
            .in_("user_id", owners).in_("ad_id", ad_ids).execute(),
        )
        return [r for r in (res.data or []) if isinstance(r, dict)]

    try:
        rows = await asyncio.to_thread(_fetch)
    except Exception:  # noqa: BLE001 — sem miniatura a linha ainda serve
        logger.exception("[chat] miniaturas indisponiveis")
        return {}
    out: dict[str, str] = {}
    for r in rows:
        url = build_public_storage_url(DEFAULT_BUCKET, str(r.get("thumb_storage_path") or ""))
        if url and r.get("ad_id"):
            out.setdefault(str(r["ad_id"]), url)
    return out


def segments(words: Any) -> list[dict]:
    """Palavras da AssemblyAI ({text, start ms}) em frases com o segundo em que começam."""
    out: list[dict] = []
    cur: list[str] = []
    start: Optional[int] = None
    for w in words if isinstance(words, list) else []:
        text = str((w or {}).get("text") or "").strip() if isinstance(w, dict) else ""
        if not text:
            continue
        if start is None:
            ms = w.get("start")
            start = int(ms) // 1000 if isinstance(ms, (int, float)) else (out[-1]["s"] if out else 0)
        cur.append(text)
        if _SENTENCE_END.search(text) or len(cur) >= _MAX_WORDS:
            out.append({"s": start, "texto": " ".join(cur)})
            cur, start = [], None
    if cur:
        out.append({"s": start or 0, "texto": " ".join(cur)})
    return out[:MAX_SEGMENTS]


async def transcript_segments(sb: Any, owners: list[str], name: str) -> Optional[list[dict]]:
    """Frases com tempo da transcrição pronta do anúncio; None quando não há."""
    if not owners or not name:
        return None

    def _fetch() -> list[dict]:
        res = with_postgrest_retry(
            "chat:transcript_segments",
            lambda: sb.table("ad_transcriptions").select("timestamped_text, full_text")
            .in_("user_id", owners).eq("ad_name", name).eq("status", "completed").limit(1).execute(),
        )
        return [r for r in (res.data or []) if isinstance(r, dict)]

    try:
        rows = await asyncio.to_thread(_fetch)
    except Exception:  # noqa: BLE001
        logger.exception("[chat] transcricao indisponivel")
        return None
    if not rows:
        return None
    segs = segments(rows[0].get("timestamped_text"))
    if not segs and str(rows[0].get("full_text") or "").strip():
        segs = [{"s": 0, "texto": str(rows[0]["full_text"]).strip()[:2000]}]
    return segs or None
