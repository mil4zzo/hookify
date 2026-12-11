"""Perfil dos dados no `contexto` do MCP: o bloco aparece, falha dele não derruba o contexto,
e o teto próprio chega ao sandbox. O SQL em si (números = ad_daily) é provado no laboratório."""
import asyncio
from datetime import date
from unittest import mock

import pytest

from app.core import config
from app.services.chat import mcp, profile, sandbox
from app.services.chat.scope import ChatScope, ScopePack

P1, P2 = "11111111-0000-4000-8000-000000000001", "22222222-0000-4000-8000-000000000002"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _scope(*packs, action_key="action:lead", conv_key_id=7) -> ChatScope:
    sp = [ScopePack(pid, "u1", "dono", name, date(2026, 8, 1), date(2026, 8, 31)) for pid, name in packs]
    return ChatScope("u1", "tok", sp, [], action_key, conv_key_id, 80.0, date(2026, 8, 1), date(2026, 8, 31))


def _row(pack_id, tot=0, **kw):
    base = {"pack_id": pack_id, "tot": tot, "d0": "2026-08-02", "d1": "2026-08-30", "anuncios": 12, "campanhas": 3,
            "conjuntos": 5, "moeda": "BRL", "moedas": 1, "gasto": 12345.5, "leads": 100, "mql": 40, "resultados": 321,
            "mql_leadscore_min": 80}
    return {**base, **kw}


def _fake_run_query(core_rows, media_rows=None, core_ms=50, log=None):
    async def fake(sql, token, params=None, *, timeout_s=None):
        if log is not None:
            log.append(("media" if "gasto_video" in sql else "core", timeout_s))
        if "gasto_video" in sql:
            return sandbox.QueryResult(media_rows or [], None, 10)
        return sandbox.QueryResult(core_rows, None, core_ms)
    return fake


def _contexto(monkeypatch, sc, fake_run_query):
    """call_tool("contexto") inteiro, com o banco trocado por dubles."""
    monkeypatch.setattr(mcp, "_conflicts_cached", lambda sb, uid, ids: [])
    monkeypatch.setattr(mcp.scope_mod, "open_scope", lambda *a: sc)
    monkeypatch.setattr(mcp.scope_mod, "close_scope", lambda *a: None)
    monkeypatch.setattr(mcp.criteria_mod, "resolve_criteria", lambda *a: None)
    monkeypatch.setattr(mcp, "_events", lambda sb, ids: ["action:lead"])
    monkeypatch.setattr(mcp.judgment_tool, "setup_line_for", lambda sb, s: None)
    monkeypatch.setattr(sandbox, "run_query", fake_run_query)
    return _run(mcp.call_tool(object(), "u1", "contexto", {"packs": [p.pack_id for p in sc.packs], "evento": "action:lead"}))


def test_contexto_traz_o_perfil_dos_dados(monkeypatch):
    sc = _scope((P1, "Pack A"))
    media = [{"pack_id": P1, "tot": 0, "gasto_video": 8000.0, "gasto_imagem": 4000.0}]
    text, ok, _tela, _infra = _contexto(monkeypatch, sc, _fake_run_query([_row(P1)], media))
    assert ok
    assert "Perfil dos dados" in text
    linha = next(l for l in text.splitlines() if l.startswith("- Pack A:"))
    for trecho in ("2026-08-02 a 2026-08-30", "12 anúncios (por nome)", "3 campanhas e 5 conjuntos com entrega",
                   "gasto 12.345,50 BRL", "100 leads com nota (40 MQL, corte ≥ 80)", "321 resultados de lead",
                   "vídeo 65% / imagem 32% / formato desconhecido 3%"):
        assert trecho in linha, trecho
    assert "- Total" not in text                     # 1 pack: sem linha de total
    assert text.index("Perfil dos dados") > text.index("Hoje é")   # depois do setup, que o perfil complementa
    assert text.rstrip().endswith(".") and "Eventos de conversão disponíveis" in text   # o resto do contexto segue


def test_varios_packs_tem_total_e_mql_indisponivel_quando_cortes_diferem(monkeypatch):
    sc = _scope((P1, "Pack A"), (P2, "Pack B"))
    rows = [_row(P1), _row(P2, mql_leadscore_min=None, mql=None, gasto=100),
            _row(None, tot=1, mql=None, anuncios=20, gasto=12445.5)]
    text, ok, *_ = _contexto(monkeypatch, sc, _fake_run_query(rows, core_ms=5000))
    assert ok and "- Pack A:" in text and "- Pack B:" in text
    total = next(l for l in text.splitlines() if l.startswith("- Total"))
    assert "20 anúncios" in total and "MQL indisponível" in total and "12.445,50" in total
    assert "(MQL indisponível: pack sem corte de MQL)" in next(l for l in text.splitlines() if l.startswith("- Pack B:"))


def test_perfil_que_falha_nao_derruba_o_contexto(monkeypatch):
    sc = _scope((P1, "Pack A"))

    async def estoura(sql, token, params=None, *, timeout_s=None):
        return sandbox.QueryResult([], None, 6000, error="cancelado", sqlstate="57014")
    text, ok, *_ = _contexto(monkeypatch, sc, estoura)
    assert ok and "Perfil dos dados: não veio desta vez" in text
    assert "Hoje é" in text and "Eventos de conversão disponíveis" in text      # regras + setup + eventos intactos


def test_perfil_que_levanta_excecao_nao_derruba_o_contexto(monkeypatch):
    sc = _scope((P1, "Pack A"))

    async def quebra(sql, token, params=None, *, timeout_s=None):
        raise RuntimeError("pool morreu")
    text, ok, *_ = _contexto(monkeypatch, sc, quebra)
    assert ok and "Perfil dos dados: não veio desta vez" in text and "Eventos de conversão disponíveis" in text


def test_linha_defeituosa_do_banco_nao_derruba_o_contexto(monkeypatch):
    sc = _scope((P1, "Pack A"))
    text, ok, *_ = _contexto(monkeypatch, sc, _fake_run_query([{"pack_id": P1, "tot": 0, "d0": "2026-08-02", "gasto": "x"}]))
    assert ok and "não veio desta vez" in text


def test_pack_sem_linha_e_pack_sem_lead_nao_inventam_numero(monkeypatch):
    sc = _scope((P1, "Pack A"), (P2, "Pack B"), action_key=None, conv_key_id=None)
    rows = [_row(P1, leads=0, mql=0, resultados=0), _row(None, tot=1)]          # P2 nem volta do group by
    text, ok, *_ = _contexto(monkeypatch, sc, _fake_run_query(rows, core_ms=5000))
    assert "- Pack B: sem entrega no histórico." in text
    assert "sem leads com nota" in next(l for l in text.splitlines() if l.startswith("- Pack A:"))
    assert "resultados de" not in text                                              # sem evento, sem resultados


def test_mix_de_midia_so_quando_a_consulta_principal_foi_rapida(monkeypatch):
    sc = _scope((P1, "Pack A"))
    for core_ms, esperado in ((50, ["core", "media"]), (5000, ["core"])):
        log: list = []
        _contexto(monkeypatch, sc, _fake_run_query([_row(P1)], core_ms=core_ms, log=log))
        assert [k for k, _t in log] == esperado


def test_perfil_roda_com_teto_proprio_menor_que_o_do_run_query(monkeypatch):
    log: list = []
    _contexto(monkeypatch, _scope((P1, "Pack A")), _fake_run_query([_row(P1)], log=log))
    assert log[0][1] == config.CHAT_PROFILE_TIMEOUT_S < config.CHAT_SANDBOX_STATEMENT_TIMEOUT_S


def test_muitos_packs_trazem_so_o_total():
    packs = [(f"{i:08d}-0000-4000-8000-000000000000", f"P{i}") for i in range(profile.MAX_PACK_LINES + 1)]
    sc = _scope(*packs)
    out = profile.render(sc, [_row(None, tot=1)])
    assert out.count("\n- ") == 1 and "- Total" in out and f"{len(packs)} packs" in out
    assert "tot = 1" in profile._sql(len(packs)) and "tot = 0" in profile._sql(1)


def test_sandbox_aplica_o_teto_pedido_e_nao_passa_do_padrao():
    """`timeout_s` vira o SET LOCAL e o prazo do cliente (com a folga de sempre); sem ele, nada muda."""
    seen: list = []

    class _Tx:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class _Conn:
        def transaction(self, readonly=False):
            return _Tx()

        async def execute(self, sql, *a, **k):
            seen.append(sql)

        async def fetchval(self, sql, *a, timeout=None):
            if "set_config" not in sql:
                seen.append(("client", timeout))
                return "[]"

    class _Acquire:
        async def __aenter__(self):
            return _Conn()

        async def __aexit__(self, *a):
            return False

    class _Pool:
        def acquire(self, timeout=None):
            return _Acquire()

    async def _pool():
        return _Pool()

    with mock.patch.object(sandbox, "get_pool", _pool):
        for pedido, stmt, cliente in ((6, 6, 8), (None, 10, 12), (99, 10, 12)):
            seen.clear()
            assert _run(sandbox.run_query("select 1", "t", timeout_s=pedido)).ok
            assert seen == [f"SET LOCAL statement_timeout = '{stmt}s'", ("client", cliente)]


@pytest.mark.parametrize("n, quer", [(1, "tot = 0"), (2, "true"), (profile.MAX_PACK_LINES + 1, "tot = 1")])
def test_filtro_de_linhas_do_sql(n, quer):
    assert quer in profile._sql(n) and quer in profile._media_sql(n)
