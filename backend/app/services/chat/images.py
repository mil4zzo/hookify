"""`get_images` (so no MCP): as miniaturas dos anuncios como blocos de imagem do tools/call,
para o Claude do cliente ver o criativo (comparar vencedores, ler o visual).

Seguranca (SSRF): o modelo so passa NOMES/ad_ids. Eles passam pelo sandbox (so anuncios do
escopo voltam), a URL sai do banco (`thumb_storage_path`, via media.thumbnails) e so se baixa
de uma URL do Storage publico do NOSSO Supabase, sem seguir redirect. URL vinda do modelo
nao existe nesse caminho.

Custo: ate MAX_IMAGES por chamada, baixadas em paralelo, lado maior reduzido a MAX_SIDE px e
re-codificado em JPEG. Anuncio sem miniatura (ou cujo download falhou) vira texto, nao erro.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import time
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx
from PIL import Image

from app.core import config
from app.services.chat import media, sandbox
from app.services.chat.list_ads_tool import top_variation
from app.services.chat.scope import ChatScope
from app.services.chat.tools import DATA_FRAME, _targets

logger = logging.getLogger(__name__)

TOOL_NAME = "get_images"
MAX_IMAGES = 6
MAX_SIDE = 512
JPEG_QUALITY = 80
TIMEOUT_S = 6.0
MAX_DOWNLOAD_BYTES = 4_000_000
LOW_RES_PX = 200   # no Storage ~60% das miniaturas tem 64x64 (o padrao da Meta): o modelo precisa saber
_STORAGE_PREFIX = "/storage/v1/object/public/"
_transport: Optional[httpx.AsyncBaseTransport] = None   # so os testes trocam

TOOL_DEFINITION: dict = {
    "name": TOOL_NAME,
    "description": (
        f"As IMAGENS (miniaturas) de ate {MAX_IMAGES} anuncios dos packs desta conversa, pelo NOME (padrao) "
        "ou ad_id, para voce VER o criativo (visual, texto na arte, composicao) — ex.: comparar os vencedores. "
        "Cada imagem vem precedida do nome do anuncio. Anuncio sem miniatura volta listado em `sem_imagem`. "
        "Para video e a capa; nao ha frames."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "anuncios": {"type": "array", "items": {"type": "string"},
                         "description": "Nomes dos anuncios, exatamente como na coluna `anuncio` — o padrao."},
            "ad_ids": {"type": "array", "items": {"type": "string"},
                       "description": "So quando a pergunta for sobre as VARIACOES de um anuncio (cada ad_id)."},
        },
    },
}


def _is_storage_url(url: str) -> bool:
    base, u = urlsplit(config.SUPABASE_URL or ""), urlsplit(url)
    return bool(base.netloc) and (u.scheme, u.netloc) == (base.scheme, base.netloc) and u.path.startswith(_STORAGE_PREFIX)


async def _download(client: httpx.AsyncClient, url: str) -> bytes:
    if not _is_storage_url(url):
        raise ValueError("url fora do Storage")
    async with client.stream("GET", url) as r:
        r.raise_for_status()
        buf = bytearray()
        async for chunk in r.aiter_bytes():
            buf += chunk
            if len(buf) > MAX_DOWNLOAD_BYTES:
                raise ValueError("imagem grande demais")
    return bytes(buf)


def _shrink(data: bytes) -> tuple[bytes, tuple[int, int]]:
    """(JPEG, tamanho ORIGINAL). Nunca amplia."""
    img = Image.open(io.BytesIO(data))
    orig = img.size
    img.thumbnail((MAX_SIDE, MAX_SIDE))            # so reduz, mantem a proporcao
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue(), orig


async def _fetch_one(client: httpx.AsyncClient, url: str) -> tuple[bytes, tuple[int, int]]:
    return await asyncio.to_thread(_shrink, await asyncio.wait_for(_download(client, url), TIMEOUT_S))


async def _resolve(scope: ChatScope, tg: Any) -> list[tuple[str, str]]:
    """[(nome, ad_id)] so do escopo, na ordem pedida. Por nome, a variacao que mais gastou."""
    if tg.by == "anuncio":
        ids = await top_variation(scope, tg.values, min(p.date_start for p in scope.packs), max(p.date_stop for p in scope.packs))
        return [(n, ids[n]) for n in tg.values if n in ids]
    res = await sandbox.run_query("select ad_id, anuncio from ads where ad_id = any($1::text[]) group by ad_id, anuncio",
                                  scope.token, [tg.values])
    name_of = {str(r["ad_id"]): str(r.get("anuncio") or r["ad_id"]) for r in res.rows} if res.ok else {}
    return [(name_of[i], i) for i in tg.values if i in name_of]


async def run(scope: ChatScope, sb: Any, inp: dict) -> tuple[Any, bool]:
    """(conteudo do tools/call, ok): texto de erro, ou a lista de blocos (texto + imagens)."""
    t0 = time.perf_counter()
    tg = _targets(inp, MAX_IMAGES)
    if not tg.values or not scope.token:
        return "Informe `anuncios` (nomes) ou `ad_ids` (so digitos) de anuncios desta conversa.", False
    found = await _resolve(scope, tg)
    thumbs = await media.thumbnails(sb, scope.owners, [i for _, i in found])
    found_keys = {n for n, _ in found} if tg.by == "anuncio" else {i for _, i in found}
    sem: list[dict] = [{"pedido": v, "motivo": "fora dos packs desta conversa ou sem entrega"} for v in tg.values if v not in found_keys]
    todo = [(n, i, thumbs[i]) for n, i in found if i in thumbs]
    sem += [{"pedido": n, "motivo": "sem miniatura guardada"} for n, i in found if i not in thumbs]

    async with httpx.AsyncClient(timeout=TIMEOUT_S, transport=_transport, follow_redirects=False) as client:
        got = await asyncio.gather(*(_fetch_one(client, u) for _, _, u in todo), return_exceptions=True)
    blocks: list[dict] = []
    sizes: list[int] = []
    low_res: list[int] = []
    for (n, i, _), g in zip(todo, got):
        if isinstance(g, asyncio.CancelledError):
            raise g
        if isinstance(g, BaseException):
            logger.warning("[mcp] get_images ad=%s falhou: %s", i[:6], type(g).__name__)
            sem.append({"pedido": n, "motivo": "nao consegui baixar a imagem agora"})
            continue
        data, (w, h) = g
        sizes.append(len(data))
        if max(w, h) < LOW_RES_PX:
            low_res.append(len(sizes))
        blocks += [{"type": "text", "text": f"Imagem {len(sizes)}: {n} (original {w}x{h} px)"},
                   {"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/jpeg"}]
    head: dict[str, Any] = {"imagens": len(sizes), "sem_imagem": sem}
    if low_res:
        head["baixa_resolucao"] = (f"Imagem(ns) {low_res} sao miniaturas minusculas (< {LOW_RES_PX} px): servem para cor e "
                                   "composicao, nao para ler texto na arte nem julgar detalhe.")
    note = tg.note(MAX_IMAGES)
    if note:
        head["nota"] = note
    logger.info("[mcp] get_images: %d imagem(ns), %s bytes, %d ms", len(sizes), sizes, int((time.perf_counter() - t0) * 1000))
    return [{"type": "text", "text": DATA_FRAME + json.dumps(head, ensure_ascii=False)}, *blocks], True
