"""list_ads: lista filtrada pelas regras da tela, desenhada como widget, com o link levando
a MESMA árvore (mais o corte de entrega, nos dois lados). A semântica das regras é a de
criteria.compile_criteria, provada contra a tela em supabase/tests/150_criterio_diferencial.py;
aqui se cobre o que é desta ferramenta."""
from __future__ import annotations

import asyncio
import json
import unittest
from datetime import date
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from app.services.chat import list_ads_tool as tool, sandbox
from app.services.chat.agent_loop import history_messages
from app.services.chat.scope import ChatScope, ScopePack
from app.services.chat.tools import DATA_FRAME, ToolOutcome

SCOPE = ChatScope(actor_id="u1", token="tok", packs=[ScopePack("p1", "u1", "dono", "Pack 1", date(2026, 11, 1), date(2026, 11, 30))],
                  missing_pack_ids=[], action_key="conversion:lead", conv_key_id=1, mql_cut=None,
                  fence_start=date(2026, 11, 1), fence_stop=date(2026, 11, 30))


def leaf(field, op, value):
    return {"type": "condition", "field": field, "operator": op, "value": value}


class _FakeSandbox:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    async def __call__(self, sql, token, params=None):
        self.calls.append((sql, token, params))
        return sandbox.QueryResult(self.rows, None, 1)


def _exec(inp, rows=(), criteria=None):
    fake = _FakeSandbox(list(rows))
    with mock.patch.object(sandbox, "run_query", fake), \
            mock.patch.object(tool, "load_criteria", lambda sb, uid: criteria):
        out = asyncio.run(tool.execute(SCOPE, object(), {"inicio": "2026-11-01", "fim": "2026-11-30", **inp}, ToolOutcome))
    return out, fake.calls


class TestListAds(unittest.TestCase):
    def test_ou_vira_lista_e_o_link_leva_a_mesma_arvore(self):
        tree = {"logic": "OR", "conditions": [leaf("spend", "<", "100"), leaf("spend", ">", "200")]}
        rows = [{"nome": "B", "moeda": "BRL", "spend": 300.0, "_total": 7, "_pos": 2},
                {"nome": "A", "moeda": "BRL", "spend": 50.5, "_total": 7, "_pos": 1}]
        o, calls = _exec({"regras": tree, "limite": 2}, rows)
        self.assertTrue(o.ok, o.error)
        sql, token, params = calls[0]
        self.assertEqual((token, params), ("tok", [date(2026, 11, 1), date(2026, 11, 30)]))
        self.assertIn("having coalesce(sum(impressions) > 0, false) and (", sql)
        self.assertIn(" or ", sql)
        self.assertIn("limit 2", sql)
        self.assertEqual((o.payload["total"], [r["nome"] for r in o.payload["linhas"]]), (7, ["A", "B"]))

        w = o.widget
        # sem `colunas`: a da ordem em destaque + gasto, CPMQL (CPR sem MQL) e CTR no link
        self.assertEqual([c["campo"] for c in w["colunas"]], ["spend", "cpr", "website_ctr"])
        self.assertEqual((w["destaque"], w["inicio"], w["fim"]), ("spend", "2026-11-01", "2026-11-30"))
        self.assertEqual(w["linhas"][0], {"nome": "A", "moeda": "BRL", "spend": 50.5})
        q = parse_qs(urlsplit(w["ver_no_manager"]).query)
        self.assertEqual(q["tab"], ["por-anuncio"])
        self.assertEqual(json.loads(q["regras"][0]), {"logic": "AND", "conditions": [
            tool.DELIVERED, {"type": "group", "logic": "OR", "conditions": tree["conditions"]}]})
        self.assertTrue(o.tool_result_content().startswith(DATA_FRAME))  # nome de anúncio é texto de terceiros
        self.assertEqual(o.tool_call_entry()["widget"], w)

    def test_razao_sai_em_porcentagem_e_colunas_do_filtro(self):
        o, calls = _exec({"regras": {"logic": "AND", "conditions": [leaf("hook", ">", "20")]}, "ordenar_por": "hook"},
                         [{"nome": "A", "moeda": "BRL", "spend": 10.0, "hook": 0.2345, "_total": 1, "_pos": 1}])
        self.assertTrue(o.ok, o.error)
        self.assertIn("(0.2::numeric)", calls[0][0])  # 20 digitado = 0,2 na comparação, como a tela
        self.assertEqual([c["campo"] for c in o.widget["colunas"]], ["hook", "spend", "cpr", "website_ctr"])
        self.assertEqual(o.widget["colunas"][0]["tipo"], "percent")
        self.assertEqual(o.payload["linhas"][0]["hook"], 23.45)

    def test_sem_filtro_e_lista_vazia(self):
        o, _ = _exec({})
        self.assertTrue(o.ok, o.error)
        self.assertEqual((o.payload["total"], o.widget["linhas"]), (0, []))
        q = parse_qs(urlsplit(o.widget["ver_no_manager"]).query)
        self.assertEqual(json.loads(q["regras"][0])["conditions"], [tool.DELIVERED])

    def test_o_que_nao_e_lista_volta_como_erro(self):
        for inp in ({"regras": {"logic": "AND", "conditions": [leaf("lead_margin", ">", "10")]}},
                    {"regras": {"logic": "AND", "conditions": [leaf("nao_existe", ">", "1")]}},
                    {"regras": "hook > 20"},
                    {"ordenar_por": "lucro"},
                    {"inicio": "2026-12-01", "fim": "2026-12-31"}):
            o, calls = _exec(inp)
            self.assertFalse(o.ok, inp)
            self.assertEqual(calls, [], inp)

    def test_criterio_entra_na_lista_e_no_link(self):
        crit = {"logic": "AND", "conditions": [leaf("impressions", ">", "3000")]}
        o, calls = _exec({"criterio": True}, criteria=crit)
        self.assertTrue(o.ok, o.error)
        self.assertIn("(3000.0::numeric)", calls[0][0])
        self.assertIn("Impressions", o.payload["nota"])
        regras = json.loads(parse_qs(urlsplit(o.widget["ver_no_manager"]).query)["regras"][0])
        self.assertEqual(regras["conditions"][1]["conditions"], crit["conditions"])
        # sem critério salvo: a lista sai sem ele, e a nota diz
        o, calls = _exec({"criterio": True}, criteria=None)
        self.assertNotIn("3000", calls[0][0])
        self.assertIn("nao tem criterio", o.payload["nota"])


class TestWidgetNoHistorico(unittest.TestCase):
    def test_placeholder_vira_a_tabela_que_a_pessoa_viu(self):
        w = {"id": "lista-1", "colunas": [{"campo": "hook", "rotulo": "Hook", "tipo": "percent"}],
             "linhas": [{"nome": "A", "hook": 23.4}], "total": 150}
        rows = [{"role": "user", "content": "quais tem hook > 20%?"},
                {"role": "assistant", "status": "complete", "content": "São 150.\n\n{{lista-1}}",
                 "tool_calls": [{"tool": "list_ads", "input": {}, "widget": w}]}]
        text = history_messages(rows, 10_000)[1]["content"][0]["text"]
        self.assertNotIn("{{lista-1}}", text)
        self.assertIn("| A | 23.4% |", text)
        self.assertIn("1 de 150", text)


if __name__ == "__main__":
    unittest.main()
