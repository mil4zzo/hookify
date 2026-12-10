# -*- coding: utf-8 -*-
"""Ferramenta get_lead_economics do chat: escolhe, filtra, ordena e formata — a conta é a
de `app.services.lead_economics` (presa à tela por test_lead_economics_compute.py).

O banco é falso aqui; a função da 196 (`chat_manager_rankings`) tem o diferencial contra
a do Manager em backend/scripts/diff_v196.sql (rodado em produção, transação desfeita).

Sabotagens feitas: média sobre só as linhas com conta (a sem lead com nota também gastou)
→ test_media_e_a_linha_de_media_da_tela falha; filtrar pela margem ARREDONDADA →
test_filtro_usa_o_valor_exato falha; não anexar os cortes às linhas →
test_vigencias_mandam_os_cortes_e_usam_os_trechos falha (vigencia_sem_dado);
deixar linha sem valor passar no filtro → test_filtro_conta_e_media_de_quem_passou falha;
trocar a função embrulhada na 196 sem trocar a do Manager → test_196_embrulha_a_funcao_do_manager;
condição de margem em % (×100) em vez de fração → test_borda_exata_da_meta_como_a_tela;
média por pack concatenando os packs → test_por_pack_campanha_em_dois_packs_conta_uma_vez;
situação desconhecida ignorada → test_entradas_invalidas_viram_mensagem.
"""
import asyncio
import json
import re
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.core import config
from app.services import lead_economics as le
from app.services.chat import lead_economics_tool as tool
from app.services.chat.scope import ChatScope, ScopePack
from app.services.chat.tools import ToolOutcome, execute_tool

ROOT = Path(__file__).resolve().parents[2]

PRODUCT = {"id": "a", "name": "Curso", "ticket": 1000, "contribution_margin": 0.5, "target_margin": 0.2}
CFG_A = {"products": [PRODUCT], "bands": [{"min": None, "product": "a", "conversion": 0.02}, {"min": 60, "product": "a", "conversion": 0.1}]}
CFG_B = {"products": [PRODUCT], "bands": [{"min": None, "product": "a", "conversion": 0.01}, {"min": 60, "product": "a", "conversion": 0.05}]}
CFG_P = {**CFG_A, "periods": [{"start": "2026-11-15", "bands": [{"min": None, "product": "a", "conversion": 0.05}]}]}


def _scope(*packs):
    return ChatScope(
        actor_id="actor", token="tok",
        packs=[ScopePack(pid, "owner", "dono", name, date(2026, 11, 1), date(2026, 11, 30)) for pid, name in packs],
        missing_pack_ids=[], action_key=None, conv_key_id=None, mql_cut=None,
        fence_start=date(2026, 11, 1), fence_stop=date(2026, 11, 30),
    )


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, data):
        self._data = data

    def select(self, *_):
        return self

    def in_(self, _col, ids):
        self._data = [r for r in self._data if r["id"] in ids]
        return self

    def execute(self):
        return _Res(self._data)


def _pieces(rows):
    """A resposta da v184: um pedaço de metadados + um pedaço por coluna (sempre, mesmo sem linha)."""
    cols = sorted({k for r in rows for k in r}) or ["ad_name"]
    return [{"row_count": len(rows), "pagination": {"has_more": False}}] + [{c: [r.get(c) for r in rows]} for c in cols]


class FakeSb:
    """packs.lead_economics + a RPC da 196, que devolve as linhas de cada pack pedido.
    Chave "p1,p2" em rows_by_pack = a resposta da consulta com esses packs juntos."""

    def __init__(self, configs: dict, rows_by_pack: dict):
        self.configs, self.rows_by_pack, self.calls, self.error = configs, rows_by_pack, [], None

    def table(self, name):
        assert name == "packs"
        return _Query([{"id": k, "lead_economics": v} for k, v in self.configs.items()])

    def rpc(self, name, params):
        assert name == "chat_manager_rankings"
        self.calls.append(params)
        if self.error:
            raise self.error
        joined = ",".join(params["p_pack_ids"])
        rows = self.rows_by_pack[joined] if joined in self.rows_by_pack else [
            r for pid in params["p_pack_ids"] for r in self.rows_by_pack.get(pid, [])]
        return _Query(_pieces([dict(r) for r in rows]))


def _row(name, packs, spend, hist, by_period=None):
    r = {"ad_name": name, "group_key": name, "pack_ids": packs, "spend": spend, "leadscore_histogram": hist}
    if by_period is not None:
        r["leadscore_by_period"] = by_period
    return r


ROWS = {
    "p1": [
        _row("Bom", ["p1"], 100.0, {"80": 30}),          # 100% faixa alta: R=10, K=5, CPL=3,33 → margem alta
        _row("Medio", ["p1"], 301.0, {"10": 20, "70": 20}),   # margem 37,4583…% (não redonda)
        _row("Ruim", ["p1"], 900.0, {"10": 25}),          # prejuízo
        _row("Sem nota", ["p1"], 500.0, {}),              # gastou, nenhum lead com nota
        _row("Misto", ["p1", "p2"], 50.0, {"80": 5}),      # p1 e p2 com cadastros diferentes
        _row("Sem gasto", ["p1"], None, {"80": 5}),        # tem teto, mas sem CPL nem margem
    ],
}


def _run(scope, sb, **inp):
    return asyncio.run(tool.run(scope, sb, {"inicio": "2026-11-01", "fim": "2026-11-30", **inp}))


class TestLeadEconomicsTool(unittest.TestCase):
    def setUp(self):
        self.scope = _scope(("p1", "Pack 1"), ("p2", "Pack 2"))
        self.sb = FakeSb({"p1": CFG_A, "p2": CFG_B}, ROWS)
        self.by_pack = {"p1": le.normalize_lead_economics(CFG_A), "p2": le.normalize_lead_economics(CFG_B)}

    def test_linhas_iguais_a_conta_espelhada(self):
        out = _run(self.scope, self.sb)
        by_name = {r["nome"]: r for r in out["linhas"]}
        for raw in ROWS["p1"]:
            outcome = le.get_row_lead_economics(raw, self.by_pack)
            if "result" not in outcome:
                self.assertNotIn(raw["ad_name"], by_name)
                continue
            r = outcome["result"]
            got = by_name[raw["ad_name"]]
            self.assertEqual(got["cpl_max"], round(r["cpl_ceiling"], 2))
            self.assertEqual(got["cpl_real"], None if r["cpl_actual"] is None else round(r["cpl_actual"], 2))
            self.assertEqual(got["margem_pct"], None if r["margin"] is None else round(r["margin"] * 100, 2))
        self.assertEqual(out["linhas_total"], 6)
        self.assertEqual(out["com_conta"], 4)
        self.assertEqual(out["indisponiveis"], {"sem_lead_com_nota": 1, "packs_com_cadastros_diferentes": 1})
        self.assertEqual(out["sem_conta"], [{"nome": "Misto", "motivo": "packs_com_cadastros_diferentes"}])
        self.assertEqual(by_name["Ruim"]["situacao"], "prejuizo")
        self.assertEqual([r["nome"] for r in out["linhas"]], ["Ruim", "Medio", "Bom", "Sem gasto"])   # gasto desc, sem valor por último

    def test_media_e_a_linha_de_media_da_tela(self):
        out = _run(self.scope, self.sb)
        expected = le.aggregate_rows_lead_economics(ROWS["p1"], self.by_pack)["aggregate"]
        self.assertEqual(out["media_todas"]["cpl_real"], round(expected["cpl_actual"], 2))
        self.assertEqual(out["media_todas"]["margem_pct"], round(expected["margin"] * 100, 2))
        self.assertEqual(out["media_todas"]["linhas_fora_da_media"], {"packs_com_cadastros_diferentes": 1})
        # O gasto da linha sem lead com nota entra no CPL Real da média (é o que a tela faz).
        self.assertEqual(expected["cpl_actual"], (100 + 301 + 900 + 500) / (30 + 40 + 25 + 5))

    def test_filtro_conta_e_media_de_quem_passou(self):
        out = _run(self.scope, self.sb, condicoes=[{"metrica": "margem", "op": ">", "valor": 10}])
        margins = {r["ad_name"]: le.get_row_lead_economics(r, self.by_pack).get("result", {}).get("margin") for r in ROWS["p1"]}
        passed = [r for r in ROWS["p1"] if margins[r["ad_name"]] is not None and margins[r["ad_name"]] > 0.1]
        self.assertIsNone(margins["Sem gasto"])   # linha sem margem nunca passa
        self.assertEqual(out["passaram_no_filtro"], len(passed))
        self.assertEqual({r["nome"] for r in out["linhas"]}, {r["ad_name"] for r in passed})
        agg = le.aggregate_rows_lead_economics(passed, self.by_pack)["aggregate"]
        self.assertEqual(out["media_das_que_passaram"]["margem_pct"], round(agg["margin"] * 100, 2))

    def test_filtro_usa_o_valor_exato(self):
        # Corte ENTRE a margem exata de "Medio" (37,4583…) e a arredondada da saída (37,46):
        # pelo valor exato ela não passa; pelo arredondado passaria.
        m = le.get_row_lead_economics(ROWS["p1"][1], self.by_pack)["result"]["margin"] * 100
        self.assertNotEqual(m, round(m, 2))
        cut = (m + round(m, 2)) / 2
        gt = _run(self.scope, self.sb, condicoes=[{"metrica": "margem", "op": ">", "valor": cut}])
        le_ = _run(self.scope, self.sb, condicoes=[{"metrica": "margem", "op": "<", "valor": cut}])
        self.assertNotIn("Medio", {r["nome"] for r in gt["linhas"]})
        self.assertIn("Medio", {r["nome"] for r in le_["linhas"]})

    def test_situacao(self):
        out = _run(self.scope, self.sb, situacao=["prejuizo"])
        self.assertEqual([r["nome"] for r in out["linhas"]], ["Ruim"])
        self.assertEqual(out["passaram_no_filtro"], 1)

    def test_faixas_so_quando_pedido(self):
        self.assertNotIn("faixas", _run(self.scope, self.sb)["linhas"][0])
        out = _run(self.scope, self.sb, faixas=True, anuncio_contem="Medio")
        medio = next(r for r in out["linhas"] if r["nome"] == "Medio")
        self.assertEqual([(f["faixa"], f["leads"], f["fatia_pct"]) for f in medio["faixas"]],
                         [("abaixo de 60", 20, 50.0), ("60 ou mais", 20, 50.0)])
        self.assertEqual(self.sb.calls[-1]["p_ad_name_contains"], "Medio")

    def test_vigencias_mandam_os_cortes_e_usam_os_trechos(self):
        sb = FakeSb({"p1": CFG_P}, {"p1": [_row("V", ["p1"], 100.0, {"80": 10, "10": 10},
                                               by_period={"0": {"80": 10}, "1": {"10": 10}})]})
        out = _run(_scope(("p1", "Pack 1")), sb, faixas=True)
        self.assertEqual(sb.calls[0]["p_lead_period_starts"], ["2026-11-15"])
        row = out["linhas"][0]
        self.assertEqual([v["a_partir_de"] for v in row["vigencias"]], ["inicio", "2026-11-15"])
        self.assertEqual(row["leads_com_nota"], 20)

    def test_agrupar_por_pack_e_tendencia(self):
        out = _run(self.scope, self.sb, agrupar_por="pack")
        # "Misto" soma dias dos dois packs: a consulta de todos não se separa, e vai pack a pack.
        self.assertEqual([c["p_pack_ids"] for c in self.sb.calls], [["p1", "p2"], ["p1"], ["p2"]])
        self.assertEqual([r["nome"] for r in out["linhas"]], ["Pack 1"])
        self.assertEqual(out["indisponiveis"], {"sem_lead_com_nota": 1})
        trend = asyncio.run(tool.run(self.scope, self.sb, {"periodos": [
            {"inicio": "2026-11-01", "fim": "2026-11-15"}, {"inicio": "2026-11-16", "fim": "2026-11-30"}]}))
        self.assertEqual(len(trend["periodos"]), 2)
        self.assertNotIn("linhas", trend["periodos"][0])
        self.assertIsNotNone(trend["periodos"][0]["media_todas"])

    def test_por_pack_com_periodos_e_uma_consulta_por_periodo_com_a_serie_de_cada_pack(self):
        rows = {"p1": [r for r in ROWS["p1"] if r["ad_name"] != "Misto"],
                "p2": [_row("Outro", ["p2"], 200.0, {"80": 10})]}
        sb = FakeSb({"p1": CFG_A, "p2": CFG_B}, rows)
        out = asyncio.run(tool.run(self.scope, sb, {"agrupar_por": "pack", "periodos": [
            {"inicio": "2026-11-01", "fim": "2026-11-15"}, {"inicio": "2026-11-16", "fim": "2026-11-30"}]}))
        self.assertEqual([c["p_pack_ids"] for c in sb.calls], [["p1", "p2"]] * 2)
        # Mesmo resultado que consultar pack a pack (o caminho com campanha em dois packs).
        alone = [_run(_scope((pid, name)), FakeSb({"p1": CFG_A, "p2": CFG_B}, rows), agrupar_por="pack")["linhas"][0]
                 for pid, name in (("p1", "Pack 1"), ("p2", "Pack 2"))]
        for period in out["periodos"]:
            self.assertEqual(sorted(period["linhas"], key=lambda r: r["nome"]), alone)

    def test_varios_periodos_trazem_a_serie_por_anuncio_igual_a_cada_periodo_sozinho(self):
        periods = [{"inicio": "2026-11-01", "fim": "2026-11-15"}, {"inicio": "2026-11-16", "fim": "2026-11-30"}]
        out = asyncio.run(tool.run(self.scope, self.sb, {"periodos": periods, "limite": 2}))
        alone = {r["nome"]: r for r in _run(self.scope, FakeSb({"p1": CFG_A, "p2": CFG_B}, ROWS))["linhas"]}
        top = sorted(alone.values(), key=lambda r: -(r["gasto"] or 0))[:2]
        self.assertEqual([r["nome"] for r in out["serie"]], [r["nome"] for r in top])
        for row in out["serie"]:
            for f in tool._SERIES_FIELDS:
                self.assertEqual(row[f], [alone[row["nome"]][f]] * 2, f)
        self.assertEqual(out["serie_total"], len(alone))
        self.assertIn("pular=2", out["aviso_serie"])
        rest = asyncio.run(tool.run(self.scope, self.sb, {"periodos": periods, "limite": 200, "pular": 2}))
        ranked = [r["nome"] for r in sorted(alone.values(), key=lambda r: -(r["gasto"] or 0))]
        self.assertEqual([r["nome"] for r in rest["serie"]], ranked[2:])
        self.assertNotIn("aviso_serie", rest)

    def test_entradas_invalidas_viram_mensagem(self):
        bad = [
            {"inicio": "ontem", "fim": "2026-11-30"},
            {"inicio": "2025-01-01", "fim": "2025-01-31"},
            {"agrupar_por": "pack", "periodos": [{"inicio": "2026-11-01", "fim": "2026-11-02"}] * 7},
            {"inicio": "2026-11-01", "fim": "2026-11-30", "condicoes": [{"metrica": "roas", "op": ">", "valor": 1}]},
            {"inicio": "2026-11-01", "fim": "2026-11-30", "condicoes": 5},
            {"inicio": "2026-11-01", "fim": "2026-11-30", "condicoes": [{"metrica": "margem", "op": [">"], "valor": 1}]},
            {"inicio": "2026-11-01", "fim": "2026-11-30", "condicoes": [{"metrica": "margem", "op": ">", "valor": 10**400}]},
            {"inicio": "2026-11-01", "fim": "2026-11-30", "situacao": ["below_target"]},
            {"inicio": "2026-11-01", "fim": "2026-11-30", "ordenar_por": "roas"},
            {"inicio": "2026-11-01", "fim": "2026-11-30", "agrupar_por": ["pack"]},
        ]
        for inp in bad:
            res = asyncio.run(execute_tool("get_lead_economics", inp, self.scope, self.sb))
            self.assertIsInstance(res, ToolOutcome)
            self.assertFalse(res.ok, inp)
            self.assertIn("error", res.payload)

    def test_situacao_em_texto_vale_como_lista(self):
        self.assertEqual([r["nome"] for r in _run(self.scope, self.sb, situacao="prejuizo")["linhas"]], ["Ruim"])

    def test_limite_infinito_nao_derruba(self):
        self.assertEqual(len(_run(self.scope, self.sb, limite=float("inf"))["linhas"]), 4)

    def test_teto_do_banco_vira_conselho(self):
        class Timeout(Exception):
            code = "57014"
        self.sb.error = Timeout()
        res = asyncio.run(execute_tool("get_lead_economics", {"inicio": "2026-11-01", "fim": "2026-11-30"}, self.scope, self.sb))
        self.assertFalse(res.ok)
        self.assertIn("tempo limite", res.payload["error"])
        self.assertEqual(len(self.sb.calls), 2)   # tentou de novo uma vez, não mais

    def test_disco_frio_estoura_uma_vez_e_a_segunda_leitura_responde(self):
        class Timeout(Exception):
            code = "57014"
        rpc = self.sb.rpc

        def once(name, params):
            self.sb.error = Timeout() if not self.sb.calls else None
            return rpc(name, params)
        self.sb.rpc = once
        out = _run(self.scope, self.sb)
        self.assertEqual(len(self.sb.calls), 2)
        self.assertTrue(out["linhas"])

    def test_borda_exata_da_meta_como_a_tela(self):
        # A tela compara em fração (alvo / 100). 0,28 * 100 = 28,000000000000004 no float:
        # comparando em % a meta de 28% deixaria de ser "<= 28".
        cfg = {**CFG_A, "products": [{**PRODUCT, "target_margin": 0.28}]}
        sb = FakeSb({"p1": cfg}, ROWS)
        le_ = _run(_scope(("p1", "Pack 1")), sb, condicoes=[{"metrica": "meta", "op": "<=", "valor": 28}])
        gt = _run(_scope(("p1", "Pack 1")), sb, condicoes=[{"metrica": "meta", "op": ">", "valor": 28}])
        self.assertEqual(le_["passaram_no_filtro"], le_["com_conta"])
        self.assertEqual(gt["passaram_no_filtro"], 0)

    def test_por_pack_campanha_em_dois_packs_conta_uma_vez(self):
        # A tela com os dois packs: UMA linha da campanha (pack_ids [p1, p2]), 10 leads com nota.
        c = {"campaign_name": "C", "group_key": "c1", "spend": 100.0, "leadscore_histogram": {"80": 10}}
        sb = FakeSb({"p1": CFG_A, "p2": CFG_A}, {
            "p1": [{**c, "pack_ids": ["p1"]}], "p2": [{**c, "pack_ids": ["p2"]}], "p1,p2": [{**c, "pack_ids": ["p1", "p2"]}]})
        out = _run(self.scope, sb, agrupar_por="pack", condicoes=[{"metrica": "margem", "op": ">", "valor": 0}])
        self.assertEqual(out["media_todas"]["leads_com_nota"], 10)
        self.assertEqual([r["leads_com_nota"] for r in out["linhas"]], [10, 10])
        self.assertNotIn("media_das_que_passaram", out)

    def test_periodo_alem_da_cerca_e_cortado_com_aviso(self):
        out = asyncio.run(tool.run(self.scope, self.sb, {"inicio": "2026-10-01", "fim": "2026-11-30"}))
        self.assertEqual(self.sb.calls[-1]["p_date_start"], "2026-11-01")
        self.assertIn("cortado", out["nota"])

    def test_sem_cadastro_nenhum(self):
        out = _run(self.scope, FakeSb({"p1": None, "p2": None}, ROWS))
        self.assertIn("indisponivel", out)

    def test_ver_no_manager_leva_os_mesmos_filtros(self):
        out = _run(self.scope, self.sb, agrupar_por="conjunto", campanha_contem="Black (BF)",
                   condicoes=[{"metrica": "margem", "op": ">", "valor": 10}], situacao=["prejuizo"])
        url = out["ver_no_manager"]
        self.assertNotIn("(", url)  # parêntese cru fecharia o link do markdown
        q = parse_qs(urlsplit(url).query)
        self.assertEqual((q["packs"], q["inicio"], q["fim"], q["tab"]), (["p1,p2"], ["2026-11-01"], ["2026-11-30"], ["por-conjunto"]))
        self.assertEqual(json.loads(q["regras"][0]), {"logic": "AND", "conditions": [
            {"type": "condition", "field": "campaign_name", "operator": "contains", "value": "Black (BF)"},
            {"type": "condition", "field": "lead_margin", "operator": ">", "value": "10"},
            {"type": "condition", "field": "lead_margin_status", "operator": "has_any", "value": ["loss"]},
        ]})
        self.assertNotIn("ver_no_manager_aviso", out)
        # Meta não é campo da tela, e nome de anúncio num agrupamento por conjunto corta outra coisa.
        out = _run(self.scope, self.sb, agrupar_por="conjunto", anuncio_contem="x",
                   condicoes=[{"metrica": "meta", "op": ">", "valor": 10}])
        self.assertNotIn("regras", parse_qs(urlsplit(out["ver_no_manager"]).query))
        self.assertIn("ver_no_manager_aviso", out)
        self.assertNotIn("ver_no_manager", _run(self.scope, self.sb, agrupar_por="pack"))

    def test_execute_leva_o_link_para_o_widget(self):
        from app.services.chat.tools import ToolOutcome

        o = asyncio.run(tool.execute(self.scope, self.sb, {"inicio": "2026-11-01", "fim": "2026-11-30", "limite": 1}, ToolOutcome))
        self.assertTrue(o.ok, o.error)
        self.assertNotIn("ver_no_manager", o.payload)  # o botao e do widget, o modelo nao monta link
        w = o.widget
        self.assertTrue(w["ver_no_manager"].startswith("/manager?"))
        self.assertEqual(w["total"], o.payload["com_conta"])
        self.assertEqual(len(w["linhas"]), 1)
        self.assertEqual(set(w["linhas"][0]) - {"nome"}, {c["campo"] for c in w["colunas"]} & set(w["linhas"][0]))
        self.assertIn("widget", o.tool_call_entry())

    def test_196_embrulha_a_funcao_do_manager(self):
        self.assertEqual(tool.WRAPPED_MANAGER_RPC, config.ANALYTICS_MANAGER_COLUMNS_RPC)
        # a definição VIGENTE do invólucro é a da última migration que o recria
        migs = sorted(f for f in (ROOT / "supabase" / "migrations").glob("[0-9][0-9][0-9]_*.sql")
                      if "rollback" not in f.name and "FUNCTION public.chat_manager_rankings(" in f.read_text(encoding="utf-8"))
        sql = migs[-1].read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r"public\.(fetch_manager_rankings_v\d+)\(", sql)), {tool.WRAPPED_MANAGER_RPC}, migs[-1].name)


if __name__ == "__main__":
    unittest.main()
