# -*- coding: utf-8 -*-
"""explain_change: por que o CPR/CPMQL mudou entre dois períodos.

Paridade: a fixture `frontend/lib/metrics/__tests__/fixtures/diagnostics_cases.json` é GERADA por
`frontend/scripts/generate-diagnostics-fixture.ts` com `decomposePack` + `attributeAllDriversToAds`
da tela (o teste TS irmão confere que ela é a saída atual do gerador). O espelho Python tem de dar o
mesmo número, com tolerância 1e-9 relativa (o `log` do V8 e o da libc podem diferir no último bit).

Sabotagens feitas (11/12): log-mean trocado pela média aritmética e sinal do CPM invertido →
paridade (46 casos) E fechamento caem; mistura sem centrar (r̄·Δw em vez de (r̄ − r̄_pack)·Δw) →
só a paridade cai (42 casos): a soma não muda, porque Σ Δw = 0 — por isso a fixture, e não só o fechamento.
"""
import asyncio
import json
import math
import unittest
from datetime import date
from pathlib import Path

from app.services.chat import explain_change_tool as tool, sandbox
from app.services.chat.sandbox import QueryResult
from app.services.chat.scope import ChatScope, ScopePack
from app.services.chat.tools import TOOL_NAMES, execute_tool

FIXTURE = (Path(__file__).resolve().parents[2]
           / "frontend" / "lib" / "metrics" / "__tests__" / "fixtures" / "diagnostics_cases.json")
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))


def _close(a, b):
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def _rows(snaps):
    def c(d):
        return {"spend": d["spend"], "impressions": d["impressions"], "inline": d["inlineLinkClicks"],
                "lpv": d["lpv"], "results": d["results"], "mqls": d["mqls"]}
    return [{"key": s["adKey"], "prev": c(s["prev"]), "last": c(s["last"])} for s in snaps]


class TestParidade(unittest.TestCase):
    def test_paridade_com_diagnostics_ts(self):
        self.assertGreater(len(CASES), 40)
        for case in CASES:
            with self.subTest(case["name"]):
                rows = _rows(case["snaps"])
                dec = tool.decompose(rows, case["target"])
                exp = case["expected"]["decomposition"]
                for py, ts in (("target_prev", "targetPrev"), ("target_last", "targetLast"), ("delta", "deltaCurrency"),
                               ("residual", "residualCurrency")):
                    self.assertTrue(_close(dec[py], exp[ts]), (py, dec[py], exp[ts]))
                self.assertEqual(dec["min_volume_ok"], exp["minVolumeOk"])
                for d, e in zip(dec["drivers"], exp["drivers"], strict=True):
                    self.assertEqual((d["driver"], d["status"]), (e["driver"], e["status"]))
                    for py, ts in (("contribution", "contributionCurrency"), ("rate_prev", "ratePrev"), ("rate_last", "rateLast")):
                        self.assertTrue(_close(d[py], e[ts]), (d["driver"], py, d[py], e[ts]))
                got = {a["key"]: a for a in tool.attribute(rows, dec)}
                for e in case["expected"]["ads"]:
                    a = got[e["adKey"]]
                    for py, ts in (("total", "totalContributionCurrency"), ("rate", "ratePartCurrency"), ("mix", "mixPartCurrency"),
                                   ("spend_share_prev", "spendSharePrev"), ("spend_share_last", "spendShareLast")):
                        self.assertTrue(_close(a[py], e[ts]), (e["adKey"], py, a[py], e[ts]))
                    self.assertEqual(list(a["parts"]), [p["driver"] for p in e["driverParts"]])
                    for p in e["driverParts"]:
                        self.assertTrue(_close(a["parts"][p["driver"]], p["currency"]))

    def test_lmdi_fecha_sem_residuo_e_linhas_somam_os_fatores(self):
        fechados = 0
        for case in CASES:
            rows = _rows(case["snaps"])
            dec = tool.decompose(rows, case["target"])
            if dec["delta"] is None or any(d["status"] != "ok" for d in dec["drivers"]):
                continue
            fechados += 1
            soma = sum(d["contribution"] for d in dec["drivers"])
            self.assertAlmostEqual(soma, dec["delta"], delta=1e-9 * max(1, abs(dec["delta"])), msg=case["name"])
            linhas = sum(a["total"] for a in tool.attribute(rows, dec))
            self.assertAlmostEqual(linhas, dec["delta"], delta=1e-8 * max(1, abs(dec["delta"])), msg=case["name"])
        self.assertGreater(fechados, 20)


# ─── A ferramenta, com o sandbox falso ───────────────────────────────────────
A = {"periodo_a": {"inicio": "2026-11-01", "fim": "2026-11-07"}, "periodo_b": {"inicio": "2026-11-08", "fim": "2026-11-14"}}


def _scope(action_key="action:lead"):
    return ChatScope(actor_id="actor", token="tok",
                     packs=[ScopePack("p1", "owner", "dono", "Pack 1", date(2026, 11, 1), date(2026, 11, 30))],
                     missing_pack_ids=[], action_key=action_key, conv_key_id=None, mql_cut=None,
                     fence_start=date(2026, 11, 1), fence_stop=date(2026, 11, 30))


def _db_row(k, a, b, moeda="BRL"):
    """a/b = (gasto, impressões, cliques no link, lpv, resultados, mqls) de cada período; o banco falso
    devolve a linha do período da consulta (e só se teve entrega, como o `having`)."""
    f = ("spend", "impressions", "inline", "lpv", "results", "mqls")
    return {p: {"k": k, "moeda_min": moeda, "moeda_max": moeda, **dict(zip(f, v))} for p, v in (("a", a), ("b", b))}


class _Fake:
    def __init__(self, rows, truncated=None):
        self.rows, self.truncated, self.calls = rows, truncated, []

    async def __call__(self, sql, token, params=None, max_rows=None, max_bytes=None):
        self.calls.append((sql, params, max_rows, max_bytes))
        if "max(conjunto)" in sql or "max(campanha)" in sql:
            return QueryResult([{"k": k, "nome": f"nome {k}"} for k in params[0]], None, 1)
        side = "a" if params[0] <= date(2026, 11, 7) else "b"
        rows = [r[side] for r in self.rows]
        return QueryResult(rows, self.truncated, 1)


def _run(rows, inp=None, scope=None, truncated=None):
    fake = _Fake(rows, truncated)
    orig = sandbox.run_query
    sandbox.run_query = fake
    try:
        out = asyncio.run(execute_tool("explain_change", {**A, **(inp or {})}, scope or _scope(), None))
    finally:
        sandbox.run_query = orig
    return out, fake


ROWS = [
    _db_row("Escalou", (100, 10000, 200, 150, 10, 4), (400, 30000, 500, 300, 15, 5)),
    _db_row("Estavel", (300, 30000, 600, 450, 30, 12), (280, 28000, 560, 420, 29, 11)),
    _db_row("Morreu", (200, 15000, 300, 240, 20, 8), (0, 0, 0, 0, 0, 0)),
    _db_row("Novo", (0, 0, 0, 0, 0, 0), (50, 6000, 90, 50, 1, 0)),
]


class TestFerramenta(unittest.TestCase):
    def test_uma_consulta_por_semana_e_soma_os_pedacos(self):
        rows = [_db_row("x", (100, 10000, 200, 150, 10, 2), (130, 10000, 200, 150, 10, 2))]
        out, fake = _run(rows, {"periodo_a": {"inicio": "2026-11-01", "fim": "2026-11-07"},
                                "periodo_b": {"inicio": "2026-11-08", "fim": "2026-11-28"}})
        self.assertEqual([(str(c[1][0]), str(c[1][1])) for c in fake.calls],
                         [("2026-11-01", "2026-11-07"), ("2026-11-08", "2026-11-14"), ("2026-11-15", "2026-11-21"),
                          ("2026-11-22", "2026-11-28")])
        self.assertEqual(out.payload["periodo_b"]["gasto"], 390)  # três semanas de 130
        out, fake = _run(rows, {"periodo_b": {"inicio": "2026-11-01", "fim": "2026-11-30"}, "periodo_a": {"inicio": "2026-11-01", "fim": "2026-11-01"}})
        self.assertTrue(out.ok, out.payload)
        self.assertEqual(len(fake.calls), 1 + 5)

    def test_registrada(self):
        self.assertIn("explain_change", TOOL_NAMES)

    def test_fecha_exato_e_traz_mistura_e_top(self):
        out, fake = _run(ROWS, {"top": 2})
        self.assertTrue(out.ok, out.payload)
        p = out.payload
        self.assertEqual([[str(x) for x in c[1]] for c in fake.calls],
                         [["2026-11-01", "2026-11-07", "None"], ["2026-11-08", "2026-11-14", "None"]])
        self.assertEqual(fake.calls[0][2], tool.MAX_KEYS)
        cpr_a, cpr_b = 600 / 60, 730 / 45
        self.assertAlmostEqual(p["periodo_a"]["cpr"], round(cpr_a, 2))
        self.assertAlmostEqual(p["periodo_b"]["cpr"], round(cpr_b, 2))
        self.assertEqual(p["variacao"]["direcao"], "subiu")
        self.assertAlmostEqual(p["variacao"]["absoluta"], round(cpr_b - cpr_a, 2))
        self.assertEqual({f["fator"] for f in p["fatores"]}, {"cpm", "website_ctr", "connect_rate", "page_conv"})
        self.assertEqual(p["fechamento"]["residuo"], 0)
        self.assertAlmostEqual(sum(f["contribuicao"] for f in p["fatores"]), p["variacao"]["absoluta"], delta=0.03)
        self.assertAlmostEqual(sum(f["pct_da_variacao"] for f in p["fatores"]), 100, delta=0.3)
        m = p["mistura"]
        self.assertAlmostEqual(m["por_desempenho"] + m["por_mistura"], p["variacao"]["absoluta"], delta=0.02)
        self.assertEqual(len(p["maiores_contribuintes"]), 2)
        self.assertEqual(p["demais"]["linhas"], 2)
        total = sum(x["contribuicao"] for x in p["maiores_contribuintes"]) + p["demais"]["contribuicao"]
        self.assertAlmostEqual(total, p["variacao"]["absoluta"], delta=0.03)
        self.assertNotIn("volume_baixo", p)
        self.assertEqual(set(p["em_pct"]), {"website_ctr", "connect_rate", "page_conv"})

    def test_sem_resultado_em_a_nao_inventa_numero(self):
        out, _ = _run([_db_row("x", (100, 10000, 200, 150, 0, 0), (120, 11000, 210, 160, 5, 1))])
        self.assertTrue(out.ok)
        self.assertNotIn("fatores", out.payload)
        self.assertIsNone(out.payload["periodo_a"]["cpr"])
        self.assertIn("Periodo A sem nenhum resultado", out.payload["sem_decomposicao"])

    def test_periodo_sem_entrega(self):
        out, _ = _run([_db_row("x", (0, 0, 0, 0, 0, 0), (120, 11000, 210, 160, 5, 1))])
        self.assertIn("Periodo A sem entrega", out.payload["sem_decomposicao"])
        out, _ = _run([])
        self.assertIn("Periodo A e B sem entrega", out.payload["sem_decomposicao"])

    def test_formulario_sem_lpv_deixa_residuo_dito(self):
        out, _ = _run([_db_row("f1", (300, 30000, 600, 0, 40, 0), (420, 33000, 640, 0, 38, 0)),
                       _db_row("f2", (100, 9000, 150, 0, 12, 0), (60, 7000, 120, 0, 9, 0))])
        p = out.payload
        self.assertEqual({f["fator"] for f in p["fatores"]}, {"cpm", "website_ctr"})
        self.assertEqual({f["fator"] for f in p["fatores_sem_conta"]}, {"connect_rate", "page_conv"})
        self.assertNotEqual(p["fechamento"]["residuo"], 0)
        self.assertIn("aviso", p["fechamento"])
        self.assertAlmostEqual(p["fechamento"]["soma_dos_fatores"] + p["fechamento"]["residuo"], p["variacao"]["absoluta"], delta=0.02)

    def test_volume_baixo_avisa(self):
        out, _ = _run([_db_row("x", (10, 400, 8, 6, 2, 0), (12, 450, 9, 7, 1, 0))])
        self.assertIn("volume_baixo", out.payload)

    def test_recusas_honestas(self):
        out, fake = _run(ROWS, scope=_scope(action_key=None))
        self.assertFalse(out.ok)
        self.assertIn("evento", out.payload["error"])
        self.assertEqual(fake.calls, [])
        out, _ = _run([_db_row("x", (1, 1, 1, 1, 1, 1), (1, 1, 1, 1, 1, 1)), _db_row("y", (1, 1, 1, 1, 1, 1), (1, 1, 1, 1, 1, 1), "USD")])
        self.assertIn("moedas diferentes", out.payload["error"])
        out, _ = _run([_db_row("x", (100, 10000, 200, 150, 10, None), (100, 10000, 200, 150, 10, 3))], {"alvo": "cpmql"})
        self.assertIn("MQL indisponivel", out.payload["error"])
        out, _ = _run(ROWS, truncated="rows")
        self.assertIn("conta precisa de todas", out.payload["error"])
        out, _ = _run(ROWS, {"periodo_b": "ontem"})
        self.assertFalse(out.ok)

    def test_cpmql_inclui_taxa_de_mql(self):
        out, _ = _run(ROWS, {"alvo": "cpmql"})
        p = out.payload
        self.assertEqual(p["periodo_a"]["cpmql"], round(600 / 24, 2))
        self.assertIn("mql_rate", {f["fator"] for f in p["fatores"]})
        self.assertAlmostEqual(sum(f["contribuicao"] for f in p["fatores"]), p["variacao"]["absoluta"], delta=0.03)

    def test_nivel_campanha_traz_nome(self):
        out, fake = _run([_db_row("111", (100, 10000, 200, 150, 10, 0), (130, 10000, 200, 150, 10, 0)),
                          _db_row("222", (100, 10000, 200, 150, 10, 0), (100, 10000, 200, 150, 10, 0))], {"nivel": "campanha"})
        self.assertIn("select campaign_id as k", fake.calls[0][0])
        top = out.payload["maiores_contribuintes"]
        self.assertEqual((top[0]["id"], top[0]["nome"]), ("111", "nome 111"))
        self.assertEqual(len(top), 1)  # a campanha que não mudou não contribui


if __name__ == "__main__":
    unittest.main()
