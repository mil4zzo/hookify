"""get_images (só MCP): miniaturas do Storage como blocos de imagem do tools/call."""
import asyncio
import base64
import io
import json

import httpx
import pytest
from PIL import Image

from app.services.chat import images, mcp, sandbox, tools
from tests._chat_fakes import make_scope

SUPA = "https://abc.supabase.co"
OK_URL = SUPA + "/storage/v1/object/public/thumbs/a.jpg"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _png(size=(1200, 800), mode="RGB") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, (200, 30, 30, 255) if mode == "RGBA" else (200, 30, 30)).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def env(monkeypatch):
    """Escopo, sandbox e miniaturas falsos; o 'Storage' é um MockTransport que registra os GETs."""
    monkeypatch.setattr(images.config, "SUPABASE_URL", SUPA)
    st = {"urls": {}, "http": {}, "requested": [], "sandbox_names": None}

    async def fake_sandbox(sql, token, params=None):
        st["sandbox_names"] = params[-1]
        return sandbox.QueryResult([{"anuncio": n, "ad_id": f"id_{n}"} for n in params[-1] if n != "FORA"], None, 1)

    async def fake_thumbs(sb, owners, ad_ids):
        return {i: st["urls"][i] for i in ad_ids if i in st["urls"]}

    def handler(request: httpx.Request) -> httpx.Response:
        st["requested"].append(str(request.url))
        r = st["http"].get(str(request.url), _png())
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, httpx.Response) else httpx.Response(200, content=r)

    monkeypatch.setattr(sandbox, "run_query", fake_sandbox)
    monkeypatch.setattr(images.media, "thumbnails", fake_thumbs)
    monkeypatch.setattr(images, "_transport", httpx.MockTransport(handler))
    return st


def _blocks(names):
    content, ok = _run(images.run(make_scope(), object(), {"anuncios": names}))
    assert ok
    return content


def _head(content):
    assert content[0]["text"].startswith(tools.DATA_FRAME)
    return json.loads(content[0]["text"][len(tools.DATA_FRAME):])


def test_blocos_de_imagem_jpeg_pequenos_com_o_nome_ao_lado(env):
    env["urls"] = {"id_A": OK_URL, "id_B": SUPA + "/storage/v1/object/public/thumbs/b.jpg"}
    env["http"][env["urls"]["id_B"]] = _png((300, 900), "RGBA")      # PNG com alfa: tem de virar JPEG
    c = _blocks(["A", "B"])
    assert _head(c) == {"imagens": 2, "sem_imagem": []}      # 1200x800 e 300x900: nao e baixa resolucao
    assert [b["type"] for b in c[1:]] == ["text", "image", "text", "image"]
    assert c[1]["text"] == "Imagem 1: A (original 1200x800 px)" and c[3]["text"] == "Imagem 2: B (original 300x900 px)"
    for b, esperado in ((c[2], (512, 341)), (c[4], (171, 512))):
        assert b["mimeType"] == "image/jpeg"
        img = Image.open(io.BytesIO(base64.b64decode(b["data"])))
        assert img.format == "JPEG" and img.size == esperado


def test_tools_call_devolve_os_blocos_no_content(env, monkeypatch):
    env["urls"] = {"id_A": OK_URL}
    sc = make_scope()
    monkeypatch.setattr(mcp, "_conflicts_cached", lambda sb, uid, ids: [])
    monkeypatch.setattr(mcp.scope_mod, "open_scope", lambda *a: sc)
    monkeypatch.setattr(mcp.scope_mod, "close_scope", lambda *a: None)
    monkeypatch.setattr(mcp, "calls_today", lambda sb, uid: 0)
    logged = []
    monkeypatch.setattr(mcp, "log_call", lambda *a: logged.append(a))
    msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
           "params": {"name": "get_images", "arguments": {"packs": ["p"], "anuncios": ["A"]}}}
    r = _run(mcp.handle(msg, sb=object(), user_id="u1", token_id="t1"))["result"]
    assert r["isError"] is False and [b["type"] for b in r["content"]] == ["text", "text", "image"]
    assert "get_images" in {t["name"] for t in mcp.tool_list()}
    assert logged[0][3:5] == ("get_images", True)


def test_url_fora_do_storage_e_recusada_sem_nenhum_get(env):
    env["urls"] = {
        "id_A": "https://evil.example/storage/v1/object/public/thumbs/a.jpg",    # outro host
        "id_B": "http://abc.supabase.co/storage/v1/object/public/thumbs/b.jpg",  # outro esquema
        "id_C": SUPA + "/rest/v1/ads?select=*",                                   # fora do Storage público
        "id_D": "http://169.254.169.254/latest/meta-data/",
    }
    c = _blocks(["A", "B", "C", "D"])
    assert len(c) == 1 and _head(c)["imagens"] == 0 and len(_head(c)["sem_imagem"]) == 4
    assert env["requested"] == []


def test_miniatura_minuscula_nao_e_ampliada_e_o_modelo_e_avisado(env):
    env["urls"] = {"id_A": OK_URL}
    env["http"][OK_URL] = _png((64, 64))
    c = _blocks(["A"])
    assert c[1]["text"] == "Imagem 1: A (original 64x64 px)" and "baixa_resolucao" in _head(c)
    assert Image.open(io.BytesIO(base64.b64decode(c[2]["data"]))).size == (64, 64)


def test_redirect_nao_e_seguido(env):
    env["urls"] = {"id_A": OK_URL}
    env["http"][OK_URL] = httpx.Response(302, headers={"location": "http://169.254.169.254/x"})
    c = _blocks(["A"])
    assert _head(c)["imagens"] == 0 and env["requested"] == [OK_URL]


def test_falha_de_download_nao_derruba_a_chamada(env):
    ok2 = SUPA + "/storage/v1/object/public/thumbs/c.jpg"
    env["urls"] = {"id_A": OK_URL, "id_B": SUPA + "/storage/v1/object/public/thumbs/b.jpg", "id_C": ok2}
    env["http"][env["urls"]["id_B"]] = httpx.ConnectTimeout("lento")
    env["http"][ok2] = b"isso nao e imagem"
    c = _blocks(["A", "B", "C", "SEM_THUMB"])
    head = _head(c)
    assert head["imagens"] == 1 and [b["text"] for b in c[1:] if b["type"] == "text"] == ["Imagem 1: A (original 1200x800 px)"]
    assert {s["pedido"] for s in head["sem_imagem"]} == {"B", "C", "SEM_THUMB"}


def test_anuncio_sem_miniatura_ou_fora_do_escopo_vira_texto(env):
    c = _blocks(["A", "FORA"])
    assert len(c) == 1
    assert {s["pedido"]: s["motivo"] for s in _head(c)["sem_imagem"]}.keys() == {"A", "FORA"}


def test_teto_de_seis_imagens(env):
    nomes = [f"N{i}" for i in range(10)]
    env["urls"] = {f"id_{n}": SUPA + f"/storage/v1/object/public/thumbs/{n}.jpg" for n in nomes}
    c = _blocks(nomes)
    assert _head(c)["imagens"] == images.MAX_IMAGES == 6 and len(env["requested"]) == 6
    assert len(env["sandbox_names"]) == 6 and "alem do teto" in _head(c)["nota"]


def test_download_grande_demais_e_cortado(env, monkeypatch):
    monkeypatch.setattr(images, "MAX_DOWNLOAD_BYTES", 100)
    env["urls"] = {"id_A": OK_URL}
    assert _head(_blocks(["A"]))["imagens"] == 0


def test_o_chat_interno_nao_ganha_a_ferramenta():
    assert images.TOOL_NAME not in tools.TOOL_NAMES
    assert images.TOOL_NAME not in {d["name"] for d in tools.tool_definitions()}
