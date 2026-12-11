"""MCP do Hookify: protocolo, cota, validação de entrada e chave do rate limit."""
import asyncio

import pytest
from starlette.requests import Request

from app.core import rate_limit
from app.services.chat import mcp, prompt


def _run(coro):
    # loop próprio: asyncio.run() zera o loop global e quebra testes que usam get_event_loop()
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _call(msg, **kw):
    return _run(mcp.handle(msg, sb=object(), user_id="u1", token_id="t1", **kw))


def test_initialize_negocia_versao_e_manda_instrucoes():
    r = _call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert r["result"]["protocolVersion"] == "2025-06-18"
    assert "listar_packs" in r["result"]["instructions"]
    r = _call({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}})
    assert r["result"]["protocolVersion"] == mcp.PROTOCOL_VERSIONS[0]


def test_notificacao_nao_tem_resposta_e_metodo_desconhecido_da_erro():
    assert _call({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert _call({"jsonrpc": "2.0", "id": 3, "method": "prompts/list"})["error"]["code"] == -32601
    assert _call({"id": 4, "method": "ping"})["error"]["code"] == -32600


def test_toda_ferramenta_do_chat_pede_packs():
    tools = {t["name"]: t for t in mcp.tool_list()}
    assert tools["listar_packs"]["inputSchema"]["properties"] == {}
    for name in ("run_query", "list_ads", "show_video", "chart_series", "get_lead_economics", "explain_change", "contexto"):
        schema = tools[name]["inputSchema"]
        assert schema["required"][0] == "packs" and "evento" in schema["properties"], name


def test_cota_diaria_bloqueia_sem_chamar_a_ferramenta(monkeypatch):
    monkeypatch.setattr(mcp, "calls_today", lambda sb, uid: mcp.DAILY_CALL_QUOTA)

    async def boom(*a, **k):
        raise AssertionError("não devia chamar")
    monkeypatch.setattr(mcp, "call_tool", boom)
    r = _call({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "list_ads", "arguments": {}}})
    assert r["result"]["isError"] and "Limite" in r["result"]["content"][0]["text"]


def test_chamada_registrada_com_desfecho(monkeypatch):
    logged = []
    monkeypatch.setattr(mcp, "calls_today", lambda sb, uid: 0)
    monkeypatch.setattr(mcp, "log_call", lambda sb, uid, tid, tool, ok, ms, packs, error, inp, quota:
                        logged.append((uid, tid, tool, ok, packs, error, inp, quota)))

    async def fake(sb, uid, name, args):
        return "57014: passou do limite", False, None, False
    monkeypatch.setattr(mcp, "call_tool", fake)
    args = {"packs": ["a", "b", "c"], "sql": "select 1", "purpose": "teste"}
    r = _call({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "run_query", "arguments": args}})
    assert r["result"] == {"content": [{"type": "text", "text": "57014: passou do limite"}], "isError": True}
    # o pedido fica registrado sem os packs (já contados); estouro de tempo conta na cota
    assert logged == [("u1", "t1", "run_query", False, 3, "57014: passou do limite",
                       '{"sql": "select 1", "purpose": "teste"}', True)]
    r = _call({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "inexistente"}})
    assert r["error"]["code"] == -32602

    async def ocupado(sb, uid, name, args):
        return '{"error": "ocupado"}', False, None, True
    monkeypatch.setattr(mcp, "call_tool", ocupado)
    _call({"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "list_ads", "arguments": {"packs": ["a"]}}})
    assert logged[-1][3:] == (False, 1, '{"error": "ocupado"}', None, False)   # falha nossa: fora da cota


@pytest.mark.parametrize("erro, nossa", [("BUSY: ocupado", True), ("UNAVAILABLE: fora", True),
                                         ("internal: KeyError", True), ("57014: limite", False),
                                         ("`colunas` invalida", False)])
def test_falha_nossa_nao_conta_na_cota(monkeypatch, erro, nossa):
    from app.services.chat import tools
    sc = type("Sc", (), {"is_empty": False, "missing_pack_ids": [], "token": "tk"})()
    monkeypatch.setattr(mcp, "_conflicts_cached", lambda sb, uid, ids: [])
    monkeypatch.setattr(mcp.scope_mod, "open_scope", lambda *a: sc)
    monkeypatch.setattr(mcp.scope_mod, "close_scope", lambda *a: None)

    async def fake(name, args, scope, sb):
        return tools.ToolOutcome(name, False, {"error": erro}, 5, "x", error=erro)
    monkeypatch.setattr(mcp.chat_tools, "execute_tool", fake)
    _text, ok, _tela, infra = _run(mcp.call_tool(object(), "u1", "run_query", {"packs": ["a"]}))
    assert not ok and infra is nossa


def test_banco_fora_vira_erro_jsonrpc_e_nao_500(monkeypatch):
    def lento(sb, uid):
        raise TimeoutError("ReadTimeout")
    monkeypatch.setattr(mcp, "calls_today", lento)
    r = _call({"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "list_ads", "arguments": {}}})
    assert r["id"] == 11 and r["error"]["code"] == -32603 and "Tente de novo" in r["error"]["message"]


@pytest.mark.parametrize("args, trecho", [
    ({}, "obrigatório"),
    ({"packs": []}, "obrigatório"),
    ({"packs": [str(i) for i in range(201)]}, "No máximo"),
])
def test_packs_invalidos_voltam_como_erro_legivel_sem_banco(args, trecho):
    text, ok, _, _ = _run(mcp.call_tool(object(), "u1", "list_ads", args))
    assert not ok and trecho in text


def test_estouro_de_tempo_fica_no_log_com_o_numero_de_packs(monkeypatch, caplog):
    from app.services.chat import tools
    sc = type("Sc", (), {"packs": [object()] * 37})()

    async def fake(name, inp, scope, sb):
        return tools.ToolOutcome(name, False, {}, 10_000, "x", error="57014: A consulta passou do limite")
    monkeypatch.setattr(tools, "_dispatch", fake)
    with caplog.at_level("WARNING"):
        _run(tools.execute_tool("run_query", {}, sc, None))
    assert "pack_timeout" in caplog.text and "37 packs" in caplog.text


def test_lista_de_anuncios_vem_com_a_tela_do_mcp_apps(monkeypatch):
    tools = {t["name"]: t for t in mcp.tool_list()}
    assert tools["list_ads"]["_meta"]["ui"]["resourceUri"] == mcp.UI_LIST_ADS
    assert "_meta" not in tools["run_query"]
    monkeypatch.setattr(mcp.config, "SUPABASE_URL", "https://abc.supabase.co")
    r = _call({"jsonrpc": "2.0", "id": 8, "method": "resources/read", "params": {"uri": mcp.UI_LIST_ADS}})
    item = r["result"]["contents"][0]
    assert item["mimeType"] == "text/html;profile=mcp-app" and "ui/notifications/tool-result" in item["text"]
    assert item["_meta"]["ui"]["csp"]["resourceDomains"] == ["https://abc.supabase.co"]
    assert _call({"jsonrpc": "2.0", "id": 9, "method": "resources/read", "params": {"uri": "ui://x"}})["error"]["code"] == -32602

    monkeypatch.setattr(mcp, "calls_today", lambda sb, uid: 0)
    monkeypatch.setattr(mcp, "log_call", lambda *a: None)
    tela = {"type": "lista_anuncios", "linhas": [{"nome": "A"}]}

    async def fake(sb, uid, name, args):
        return "texto", True, tela, False
    monkeypatch.setattr(mcp, "call_tool", fake)
    r = _call({"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "list_ads", "arguments": {}}})
    assert r["result"]["structuredContent"] == tela and r["result"]["content"][0]["text"] == "texto"


def test_periodo_do_contexto():
    from datetime import date
    hoje = date(2026, 12, 5)
    assert mcp._period({}, hoje) == (date(2026, 11, 29), hoje)
    with pytest.raises(ValueError):
        mcp._period({"inicio": "2026-12-05", "fim": "2026-12-01"}, hoje)
    with pytest.raises(ValueError):
        mcp._period({"inicio": "ontem"}, hoje)


def test_regras_do_mcp_sao_as_do_chat_sem_o_widget():
    chat = prompt._rules_text()
    m = prompt._mcp_rules_text()
    assert "{{lista-1}}" in chat and "{{lista" not in m and "Widgets que a TELA" not in m
    # o miolo das regras é o mesmo texto (recortado, não copiado)
    for trecho in ("Toda razão é soma sobre soma", "Nunca refaça essa conta em SQL", "Como você responde:"):
        assert trecho in chat and trecho in m


def test_rate_limit_chaveia_mcp_pelo_token_e_nao_pelo_ip():
    def req(token):
        return Request({"type": "http", "headers": [(b"authorization", f"Bearer {token}".encode())],
                        "client": ("1.2.3.4", 1)})
    a, b = rate_limit._bucket_key(req("hkf_aaa")), rate_limit._bucket_key(req("hkf_bbb"))
    assert a.startswith("mcp:") and a != b
    assert rate_limit._match_rule("POST", "/mcp")[0] == "mcp"


class _Q:
    """Fake mínimo do PostgREST para mcp_tokens: select/eq/limit/update/execute."""

    def __init__(self, rows, log):
        self.rows, self.log, self.filters, self.upd = rows, log, {}, None

    def select(self, *_a, **_k):
        return self

    def update(self, data):
        self.upd = data
        return self

    def eq(self, col, val):
        self.filters[col] = val
        return self

    def limit(self, *_a):
        return self

    def execute(self):
        hit = [r for r in self.rows if all(r.get(k) == v for k, v in self.filters.items())]
        if self.upd:
            self.log.append(self.upd)
        return type("R", (), {"data": hit})()


def test_porta_mcp_exige_token_valido(monkeypatch):
    from fastapi.testclient import TestClient
    from app.core import config
    from app.main import app
    from app.routes import mcp as route

    rows = [{"id": "t1", "user_id": "u1", "token_hash": route.hash_token("hkf_bom"), "last_used_at": None, "revoked_at": None},
            {"id": "t2", "user_id": "u1", "token_hash": route.hash_token("hkf_velho"), "last_used_at": None, "revoked_at": "2026-01-01"}]
    updates = []
    monkeypatch.setattr(route, "get_supabase_service", lambda: type("Sb", (), {"table": lambda self, n: _Q(rows, updates)})())
    monkeypatch.setattr(config, "CHAT_ENABLED", True)
    c = TestClient(app)
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
    assert c.post("/mcp", json=init).status_code == 401
    assert c.post("/mcp", json=init, headers={"Authorization": "Bearer eyJhbGciOi.jwt.do.app"}).status_code == 401
    assert c.post("/mcp", json=init, headers={"Authorization": "Bearer hkf_velho"}).status_code == 401
    r = c.post("/mcp", json=init, headers={"Authorization": "Bearer hkf_bom"})
    assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "hookify"
    assert len(updates) == 1 and "last_used_at" in updates[0]      # último uso gravado
    note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert c.post("/mcp", json=note, headers={"Authorization": "Bearer hkf_bom"}).status_code == 202
    assert c.get("/mcp").status_code == 405


def test_porta_mcp_com_supabase_lento_devolve_erro_legivel(monkeypatch):
    from fastapi.testclient import TestClient
    from app.core import config
    from app.main import app
    from app.routes import mcp as route

    def lento(sb, authorization):
        raise TimeoutError("ReadTimeout")
    monkeypatch.setattr(route, "get_supabase_service", lambda: object())
    monkeypatch.setattr(route, "_resolve_token", lento)
    monkeypatch.setattr(config, "CHAT_ENABLED", True)
    r = TestClient(app).post("/mcp", json={"jsonrpc": "2.0", "id": 42, "method": "tools/list"},
                             headers={"Authorization": "Bearer hkf_bom"})
    assert r.status_code == 503 and r.headers["retry-after"] == "5"
    assert r.json()["id"] == 42 and r.json()["error"]["code"] == -32603


def test_ultimo_uso_que_falha_nao_derruba_a_chamada():
    from app.routes import mcp as route
    rows = [{"id": "t1", "user_id": "u1", "token_hash": route.hash_token("hkf_bom"), "last_used_at": None, "revoked_at": None}]

    class Q(_Q):
        def execute(self):
            if self.upd:
                raise TimeoutError("ReadTimeout")
            return super().execute()
    sb = type("Sb", (), {"table": lambda self, n: Q(rows, [])})()
    assert route._resolve_token(sb, "Bearer hkf_bom")["id"] == "t1"


def test_cota_conta_so_o_que_counts_quota_marca():
    filtros = {}

    class Q:
        def select(self, *a, **k):
            return self

        def eq(self, col, val):
            filtros[col] = val
            return self

        def gte(self, col, val):
            filtros[col] = val
            return self

        def limit(self, *a):
            return self

        def execute(self):
            return type("R", (), {"count": 7})()
    sb = type("Sb", (), {"table": lambda self, n: Q()})()
    assert mcp.calls_today(sb, "u1") == 7
    assert filtros["user_id"] == "u1" and filtros["counts_quota"] is True and "created_at" in filtros


def test_excecao_na_ferramenta_responde_e_nao_conta_na_cota(monkeypatch):
    logged = []
    monkeypatch.setattr(mcp, "calls_today", lambda sb, uid: 0)
    monkeypatch.setattr(mcp, "log_call", lambda *a: logged.append(a))

    async def quebra(sb, uid, name, args):
        raise KeyError("x")
    monkeypatch.setattr(mcp, "call_tool", quebra)
    r = _call({"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "list_ads", "arguments": {}}})
    assert r["result"]["isError"] and "Falha interna" in r["result"]["content"][0]["text"]
    assert logged[-1][-1] is False
