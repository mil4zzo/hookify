# -*- coding: utf-8 -*-
"""Criterio de validacao -> SQL do chat. A paridade com o avaliador da tela e provada
contra os dados reais em supabase/tests/150_criterio_diferencial.py; aqui ficam as
regras uma a uma, e a sincronia das listas com os arquivos do frontend."""
import re
import unittest
from pathlib import Path

from app.services.chat import criteria
from app.services.chat.criteria import compile_criteria, js_number, resolve_criteria
from app.services.chat.prompt import setup_block

ROOT = Path(__file__).resolve().parents[2]


def cond(field, op, value, id_="c"):
    return {"id": id_, "type": "condition", "field": field, "operator": op, "value": value}


def tree(*nodes, logic="AND"):
    return {"logic": logic, "conditions": list(nodes)}


class TestJsNumber(unittest.TestCase):
    def test_matches_javascript_number(self):
        self.assertEqual(js_number(3000), 3000.0)
        self.assertEqual(js_number("3000"), 3000.0)
        self.assertEqual(js_number(" 3000 "), 3000.0)
        self.assertEqual(js_number("0,5"), 0.5)          # virgula decimal
        self.assertEqual(js_number("1,000,5"), None)     # so a 1a virgula vira ponto: "1.000,5" e NaN
        self.assertEqual(js_number(""), 0.0)              # Number("") === 0
        self.assertEqual(js_number(None), 0.0)            # String(null ?? "") === ""
        self.assertEqual(js_number("0x10"), 16.0)
        self.assertEqual(js_number("1e3"), 1000.0)
        self.assertIsNone(js_number("1_000"))
        self.assertIsNone(js_number("abc"))
        self.assertIsNone(js_number("Infinity"))
        self.assertIsNone(js_number(True))
        self.assertEqual(js_number(["3"]), 3.0)


class TestCompile(unittest.TestCase):
    def test_default_criterion(self):
        c = compile_criteria(tree(cond("impressions", ">", 3000)), has_event=True)
        self.assertEqual(c.status, "ok")
        self.assertEqual(c.human, "Impressions > 3.000")
        self.assertIn("sum(impressions)", c.sql)
        self.assertIn("(3000.0::numeric)", c.sql)
        self.assertTrue(c.sql.startswith("(coalesce("))    # sem dado nunca vira verdadeiro

    def test_empty_and_only_ignored_conditions_are_none(self):
        self.assertEqual(compile_criteria(tree(), has_event=True).status, "none")
        self.assertEqual(compile_criteria(None, has_event=True).status, "none")
        self.assertEqual(compile_criteria(tree(cond("campo_que_saiu", ">", 1)), has_event=True).status, "none")
        self.assertEqual(compile_criteria(tree(cond("impressions", ">", "abc")), has_event=True).status, "none")
        self.assertEqual(compile_criteria(tree({"type": "group", "logic": "OR", "conditions": []}), has_event=True).status, "none")

    def test_ratio_scale_and_operators(self):
        c = compile_criteria(tree(cond("hook", ">=", 30)), has_event=True)
        self.assertIn("(0.3::numeric)", c.sql)
        self.assertEqual(c.human, "Hook ≥ 30%")
        eq = compile_criteria(tree(cond("ctr", "=", "1,5")), has_event=True)
        self.assertIn("abs(", eq.sql)
        self.assertIn("< 0.0001", eq.sql)
        vazio = compile_criteria(tree(cond("hook", "is_empty", None)), has_event=True)
        self.assertIn("is null", vazio.sql)
        self.assertEqual(vazio.human, "Hook não se aplica")

    def test_blank_value_is_zero_like_the_screen(self):
        c = compile_criteria(tree(cond("spend", ">", "")), has_event=True)
        self.assertIn("(0.0::numeric)", c.sql)

    def test_groups_and_logic(self):
        c = compile_criteria(tree(
            cond("impressions", ">", 3000),
            {"type": "group", "logic": "OR", "conditions": [cond("hook", ">=", 25), cond("ctr", ">", 1)]},
        ), has_event=True)
        self.assertEqual(c.status, "ok")
        self.assertIn(" or ", c.sql)
        self.assertIn(" and ", c.sql)
        self.assertEqual(c.human, "Impressions > 3.000 e (Hook ≥ 25% ou CTR > 1%)")

    def test_dimension_fields_make_it_unsupported_not_partial(self):
        c = compile_criteria(tree(cond("impressions", ">", 3000), cond("tags", "has_any", ["t1"])), has_event=True)
        self.assertEqual((c.status, c.sql), ("unsupported", None))
        self.assertEqual(c.unsupported_fields, ["tags"])
        c = compile_criteria(tree(cond("custom:abc:faixa", "has_any", ["A"])), has_event=True)
        self.assertEqual(c.unsupported_fields, ["colunas da planilha"])

    def test_event_metrics_without_event_are_sem_dado(self):
        c = compile_criteria(tree(cond("cpr", "<", 50)), has_event=False)
        self.assertIn("NULL::numeric", c.sql)
        self.assertNotIn("resultados", c.sql)
        c = compile_criteria(tree(cond("cpr", "<", 50)), has_event=True)
        self.assertIn("resultados", c.sql)


class _Prefs:
    def __init__(self, value=None, boom=False):
        self.value, self.boom = value, boom

    def table(self, name):
        if self.boom:
            raise ConnectionError("rede")
        assert name == "user_preferences"
        return self

    def select(self, *_a, **_k):
        return self

    def eq(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def execute(self):
        class R:
            data = [{"validation_criteria": self.value}]
        return R()


class TestResolveAndPrompt(unittest.TestCase):
    def test_resolve_reads_the_actor_and_tolerates_failure(self):
        ok = resolve_criteria(_Prefs(tree(cond("impressions", ">", 3000))), "u1", True)
        self.assertEqual(ok.status, "ok")
        self.assertEqual(resolve_criteria(_Prefs(boom=True), "u1", True).status, "unavailable")

    def test_setup_tells_the_model_each_case(self):
        from _chat_fakes import make_scope
        from datetime import date

        def texto(c):
            return setup_block(make_scope(), date(2026, 8, 1), date(2026, 8, 31), date(2026, 9, 13), None, criteria=c)

        ok = texto(compile_criteria(tree(cond("impressions", ">", 3000)), has_event=True))
        self.assertIn("Impressions > 3.000", ok)
        self.assertIn("having", ok)
        self.assertIn("todos os anúncios", ok)       # media e total nao passam pelo criterio
        self.assertIn("não configurou", texto(criteria.CompiledCriteria("none")))
        sem = texto(criteria.CompiledCriteria("unsupported", unsupported_fields=["tags"]))
        self.assertIn("tags", sem)
        self.assertIn("Não o aplique", sem)
        self.assertIn("corte padrão", texto(criteria.CompiledCriteria("unavailable")))


class TestSyncWithFrontend(unittest.TestCase):
    """Se a tela ganhar um campo de dimensao ou metrica e o chat nao souber, o criterio
    seria traduzido errado em silencio. Estes testes quebram antes."""

    def test_dimension_fields_match_fields_ts(self):
        src = (ROOT / "frontend" / "lib" / "rules" / "fields.ts").read_text(encoding="utf-8")
        block = src.split("const DIMENSION_FIELDS")[1].split("function buildMetricField")[0]
        ids = set(re.findall(r'\bid:\s*"([a-z_]+)"', block))
        self.assertEqual(ids, set(criteria.DIMENSION_FIELD_LABELS))

    def test_every_manager_metric_field_has_a_formula(self):
        src = (ROOT / "frontend" / "lib" / "metrics" / "manager.ts").read_text(encoding="utf-8")
        block = src.split("export const MANAGER_METRIC_KEYS")[1].split("];")[0]
        keys = set(re.findall(r'"([a-z0-9_]+)"', block))
        faltando = keys - set(criteria.metric_specs())
        self.assertEqual(faltando, set(), f"campo de metrica da tela sem formula no dicionario: {faltando}")


if __name__ == "__main__":
    unittest.main()
