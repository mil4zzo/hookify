# -*- coding: utf-8 -*-
"""daily_series (anúncio x dia, só as métricas pedidas) e get_judgment_criteria.

O banco é falso: a RPC do Manager soma o pedaço pedido e parte o histograma pelos cortes como
a `width_bucket` da 205; o sandbox devolve `ad_daily` por dia. A prova de que a economia do
lead de cada dia é a da tela: cada dia da série == get_lead_economics com inicio = fim = dia.
Em produção (EI.32, 22 anúncios, 28 dias): gasto e leads somados dos dias == o período inteiro.

Sabotagens feitas: dia mapeado ao corte vizinho (cuts[key] em vez de cuts[key-1]) →
test_cada_dia_igual_ao_dia_sozinho falha; sem a vigência nos cortes do pedaço → idem
(vigencia_sem_dado); gasto da semana no lugar do gasto do dia → idem (cpl_real).
"""
import asyncio
import bisect
import unittest
from unittest import mock

from app.services.chat import daily_series_tool as tool, judgment_tool, sandbox
from app.services.chat import lead_economics_tool as let
from app.services.chat.prompt import setup_block
from app.services.chat.sandbox import QueryResult
from app.services.chat.tools import execute_tool
from tests.test_chat_lead_economics import CFG_A, CFG_P, FakeSb, _Query, _pieces, _row, _scope

# anúncio -> dia -> (gasto, impressões, histograma de notas)
DAILY = {
    "Grande": {"2026-11-12": (100.0, 5000, {"80": 30}), "2026-11-14": (200.0, 9000, {"80": 40, "10": 10}),
               "2026-11-15": (300.0, 12000, {"80": 20, "10": 30}), "2026-11-20": (150.0, 5000, {"10": 5})},
    "Medio": {"2026-11-13": (80.0, 4000, {"70": 12}), "2026-11-16": (90.0, 4500, {"70": 25})},
    "Pequeno": {"2026-11-12": (5.0, 300, {})},
}


class DailySb(FakeSb):
    def __init__(self, configs, packs_extra=None):
        super().__init__(configs, {})
        self.packs_extra = packs_extra or {}

    def table(self, name):
        assert name == "packs"
        return _Query([{"id": k, "lead_economics": v, **self.packs_extra.get(k, {})} for k, v in self.configs.items()])

    def rpc(self, name, params):
        self.calls.append(params)
        a, b, cuts = params["p_date_start"], params["p_date_stop"], params["p_lead_period_starts"]
        rows = []
        for ad, days in DAILY.items():
            got = {d: v for d, v in days.items() if a <= d <= b}
            if not got:
                continue
            hist, split = {}, {}
            for d, (_, _, h) in got.items():
                key = str(bisect.bisect_right(cuts, d)) if cuts else None
                for sc, n in h.items():
                    hist[sc] = hist.get(sc, 0) + n
                    if key is not None:
                        split.setdefault(key, {})[sc] = split.setdefault(key, {}).get(sc, 0) + n
            r = _row(ad, ["p1"], sum(v[0] for v in got.values()), hist)
            if cuts:
                r["leadscore_by_period"] = split
            rows.append(r)
        return _Query(_pieces(rows))


def _fake_run_query(calls):
    async def run_query(sql, token, params=None):
        calls.append((sql, params))
        if "count(*) over ()" in sql:  # os de maior gasto
            a, b, contains, limit, offset = params
            tot = {ad: sum(v[0] for d, v in days.items() if a.isoformat() <= d <= b.isoformat()) for ad, days in DAILY.items()}
            names = sorted((n for n, s in tot.items() if s and (not contains or contains.lower() in n.lower())), key=lambda n: -tot[n])
            return QueryResult([{"k": n, "_total": len(names)} for n in names[offset:offset + limit]], None, 1)
        a, b, names = params[:3]
        rows = [{"i": names.index(ad) + 1, "dia": d, "_gasto": v[0], "spend": v[0], "cpm": v[0] * 1000 / v[1]}
                for ad, days in DAILY.items() if ad in names for d, v in days.items() if a.isoformat() <= d <= b.isoformat()]
        return QueryResult(rows, None, 1)
    return run_query


class TestDailySeries(unittest.TestCase):
    def setUp(self):
        self.scope = _scope(("p1", "Pack 1"))
        self.sb = DailySb({"p1": CFG_P})
        self.sql = []
        patcher = mock.patch.object(sandbox, "run_query", _fake_run_query(self.sql))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, **inp):
        return asyncio.run(tool.run(self.scope, self.sb, {"inicio": "2026-11-12", "fim": "2026-11-20", **inp}))

    def test_cada_dia_igual_ao_dia_sozinho(self):
        out = self._run(metricas=["spend", "cpm", "leads_com_nota", "cpl_max", "cpl_real", "margem"])
        days = out["dias"]
        self.assertEqual((days[0], len(days)), ("2026-11-12", 9))
        # 9 dias = 2 consultas (7 + 2), cada uma com um corte por dia E a vigência de 15/11.
        self.assertEqual([(c["p_date_start"], c["p_date_stop"]) for c in self.sb.calls],
                         [("2026-11-12", "2026-11-18"), ("2026-11-19", "2026-11-20")])
        self.assertIn("2026-11-15", self.sb.calls[1]["p_lead_period_starts"])
        self.assertEqual([r["nome"] for r in out["serie"]], ["Grande", "Medio", "Pequeno"])
        checked = 0
        for row in out["serie"]:
            for i, d in enumerate(days):
                alone = asyncio.run(let.run(self.scope, DailySb({"p1": CFG_P}), {"inicio": d, "fim": d}))
                line = next((r for r in alone.get("linhas") or [] if r["nome"] == row["nome"]), None)
                for k, f in tool.LEAD_METRICS.items():
                    self.assertEqual(row[k][i], line[f] if line else None, (row["nome"], d, k))
                checked += line is not None
                raw = DAILY[row["nome"]].get(d)
                self.assertEqual(row["spend"][i], raw and int(raw[0]))
        self.assertEqual(checked, 6)
        self.assertNotEqual(out["serie"][0]["cpl_max"][2], out["serie"][0]["cpl_max"][3])  # 14/11 x 15/11
        self.assertEqual(out["vigencias"], ["2026-11-15"])
        self.assertIn("get_judgment_criteria", out["aviso_vigencias"])

    def test_semana_um_rotulo_por_bloco_de_7_dias(self):
        out = self._run(metricas=["spend"], granularidade="semana")
        self.assertEqual(out["semanas"], ["2026-11-12", "2026-11-19"])     # 9 dias: 7 + 2
        self.assertIn("2 dia(s)", out["aviso_semana"])
        value_sql = [q for q, _ in self.sql if "array_position" in q]
        # a semana inteira numa linha por chave: rótulo = início do bloco, sem agrupar por dia
        self.assertTrue(value_sql and all("$1::date as dia" in q and q.rstrip().endswith("group by 1") for q in value_sql))

    def test_nivel_e_granularidade_validados(self):
        for inp, trecho in [({"nivel": "pais"}, "`nivel`"), ({"granularidade": "mes"}, "`granularidade`"),
                            ({"nivel": "campanha", "metricas": ["spend", "cpl_max"]}, "so por anuncio e por dia"),
                            ({"granularidade": "semana", "metricas": ["margem"]}, "so por anuncio e por dia"),
                            ({"nivel": "campanha", "anuncios": ["Grande"]}, "`anuncios` so vale")]:
            with self.assertRaises(tool._InputError) as ctx:
                self._run(**{"metricas": ["spend"], **inp})
            self.assertIn(trecho, str(ctx.exception))

    def test_so_o_que_foi_pedido(self):
        out = self._run(metricas=["cpm"])
        self.assertEqual(set(out["serie"][0]), {"nome", "cpm"})
        self.assertEqual(self.sb.calls, [])  # sem métrica da economia do lead, a função do Manager nem roda
        self.assertNotIn("vigencias", out)

    def test_escolha_e_paginacao(self):
        out = self._run(metricas=["spend"], limite=1)
        self.assertEqual([r["nome"] for r in out["serie"]], ["Grande"])
        self.assertIn("pular=1", out["aviso_serie"])
        self.assertEqual(self.sql[-1][1][2], ["Grande"])  # métricas só dos anúncios da página
        self.assertEqual([r["nome"] for r in self._run(metricas=["spend"], limite=1, pular=1)["serie"]], ["Medio"])
        self.assertEqual([r["nome"] for r in self._run(metricas=["spend"], anuncio_contem="QUEN")["serie"]], ["Pequeno"])
        out = self._run(metricas=["spend"], anuncios=["Pequeno", "Nao existe", "Medio"])
        self.assertEqual([r["nome"] for r in out["serie"]], ["Pequeno", "Nao existe", "Medio"])
        self.assertEqual(out["sem_entrega_no_periodo"], ["Nao existe"])
        self.assertNotIn("aviso_serie", out)

    def test_disco_frio_estoura_uma_vez_e_a_segunda_leitura_responde(self):
        inner = sandbox.run_query
        state = {"n": 0}

        async def cold_once(sql, token, params=None):
            state["n"] += 1
            if state["n"] == 1:
                return QueryResult([], None, 10000, error="tempo esgotado", sqlstate="57014")
            return await inner(sql, token, params)
        with mock.patch.object(sandbox, "run_query", cold_once):
            out = self._run(metricas=["spend"])
        self.assertEqual([r["nome"] for r in out["serie"]], ["Grande", "Medio", "Pequeno"])
        self.assertEqual(state["n"], 4)  # os de maior gasto 2x + 2 semanas

    def test_entradas_invalidas(self):
        for inp in ({}, {"metricas": ["roas"]}, {"metricas": ["spend"] + [f"x{i}" for i in range(9)]},
                    {"metricas": ["spend"], "inicio": "2025-01-01", "fim": "2025-01-31"}, {"metricas": ["spend"], "limite": "dez"}):
            res = asyncio.run(execute_tool("daily_series", {"inicio": "2026-11-12", "fim": "2026-11-20", **inp},
                                           self.scope, self.sb))
            self.assertFalse(res.ok, inp)


class TestJudgmentCriteria(unittest.TestCase):
    def test_agrupa_packs_iguais_e_avisa_vigencias(self):
        scope = _scope(("p1", "Pack 1"), ("p2", "Pack 2"), ("p3", "Pack 3"))
        sb = DailySb({"p1": CFG_P, "p2": CFG_P, "p3": None},
                     {"p1": {"mql_leadscore_min": 80}, "p2": {"mql_leadscore_min": 80}})
        packs = judgment_tool.load(sb, scope)
        out = judgment_tool.run(packs)
        self.assertEqual([g["packs"] for g in out["criterios"]], [["Pack 1", "Pack 2"], ["Pack 3"]])
        eco = out["criterios"][0]["economia_do_lead"]
        self.assertEqual([v["a_partir_de"] for v in eco["vigencias"]], ["inicio", "2026-11-15"])
        self.assertEqual(eco["vigencias"][0]["faixas"][1], {"nota_de": 60, "nota_ate_antes_de": None,
                                                            "produto": "Curso", "conversao_pct": 10.0})
        self.assertIsNone(out["criterios"][1]["economia_do_lead"])
        line = judgment_tool.setup_line(packs)
        self.assertIn("2026-11-15", line)
        self.assertIn("sem cadastro: Pack 3", line)
        from datetime import date
        self.assertIn(line, setup_block(scope, date(2026, 11, 1), date(2026, 11, 7), date(2026, 11, 8), judgment=line))

    def test_sem_cadastro_nenhum(self):
        packs = judgment_tool.load(DailySb({"p1": None}), _scope(("p1", "Pack 1")))
        self.assertIn("nenhum pack", judgment_tool.setup_line(packs))
        packs = judgment_tool.load(DailySb({"p1": CFG_A}), _scope(("p1", "Pack 1")))
        self.assertNotIn("VIGÊNCIAS", judgment_tool.setup_line(packs))


if __name__ == "__main__":
    unittest.main()
