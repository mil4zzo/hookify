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

    def test_dimension_fields_compile_with_names_for_the_user(self):
        c = compile_criteria(tree(cond("impressions", ">", 3000), cond("tags", "has_any", ["t1"]),
                                  cond("status", "has_any", ["ACTIVE"]), cond("pack_ids", "has_any", ["p1"])),
                             has_event=True, labels={"t1": "Vencedor", "p1": "Pack A"})
        self.assertEqual(c.status, "ok")
        self.assertEqual(c.human, "Impressions > 3.000 e tem a tag Vencedor e status Ativo e pack Pack A")
        self.assertIn("from tags _t", c.sql)
        self.assertIn("from ads _c", c.sql)
        # tag sem nome conhecido: o texto nao inventa, o SQL continua pelo id
        c = compile_criteria(tree(cond("tags", "has_any", ["t9"])), has_event=True)
        self.assertEqual(c.human, "tem a tag uma tag apagada")
        self.assertIn("'t9'", c.sql)

    def test_every_dimension_field_is_translated(self):
        for field_id in criteria.DIMENSION_FIELD_LABELS:
            value = 1 if field_id == "active_count" else ("2026-01-01" if field_id == "meta_created_time" else ["x"])
            op = {"tags": "has_any", "status": "has_any", "active_count": ">", "meta_created_time": ">"}.get(
                field_id, "has_any" if field_id.endswith("_ids") else "contains")
            if field_id in ("ad_name", "ad_id", "campaign_name", "adset_name"):
                value = "x"
            c = compile_criteria(tree(cond(field_id, op, value)), has_event=True)
            self.assertEqual(c.status, "ok", field_id)

    def test_only_sheet_columns_stay_unsupported(self):
        c = compile_criteria(tree(cond("impressions", ">", 3000), cond("custom:abc:faixa", "has_any", ["A"])), has_event=True)
        self.assertEqual((c.status, c.sql), ("unsupported", None))
        self.assertEqual(c.unsupported_fields, ["colunas da planilha"])

    def test_lead_economics_metrics_are_unsupported_not_ignored(self):
        # ignorar calado deixaria passar anuncio que a tela barraria pela margem
        c = compile_criteria(tree(cond("impressions", ">", 3000), cond("lead_margin", ">", 0.2)), has_event=True)
        self.assertEqual((c.status, c.sql), ("unsupported", None))
        self.assertEqual(c.unsupported_fields, ["margem do lead"])
        c = compile_criteria(tree(cond("impressions", ">", 3000), cond("lead_margin_status", "has_any", ["loss"])), has_event=True)
        self.assertEqual((c.status, c.unsupported_fields), ("unsupported", ["margem vs meta"]))

    def test_text_is_escaped_and_bad_regex_is_ignored_not_an_sql_error(self):
        c = compile_criteria(tree(cond("campaign_name", "contains", "BF's")), has_event=True)
        self.assertIn("'BF''s'", c.sql)
        # regex invalida derrubaria a consulta do modelo: sai como condicao ignorada
        self.assertEqual(compile_criteria(tree(cond("ad_name", "matches_regex", "([x")), has_event=True).status, "none")
        self.assertEqual(compile_criteria(tree(cond("ad_name", "matches_regex", "a" * 201)), has_event=True).status, "none")
        self.assertIn("~*", compile_criteria(tree(cond("ad_name", "matches_regex", "^BF")), has_event=True).sql)

    def test_screen_quirks_are_kept(self):
        # tag com operador desconhecido NAO casa (a tela devolve undefined)
        self.assertEqual(compile_criteria(tree(cond("tags", "zzz", ["t1"])), has_event=True).sql, "(false)")
        # texto com operador desconhecido e incompleto nao restringem
        self.assertEqual(compile_criteria(tree(cond("ad_name", "zzz", "a")), has_event=True).status, "none")
        self.assertEqual(compile_criteria(tree(cond("status", "has_any", [])), has_event=True).status, "none")
        # negativo de texto: NENHUM nome casa com o positivo (nao "algum nao casa")
        sql = compile_criteria(tree(cond("campaign_name", "not_contains", "BF")), has_event=True).sql
        self.assertIn("having ((not coalesce(bool_or((strpos(lower(coalesce(_c.campanha", sql)
        # pausa so conta sem nenhuma variacao ativa
        sql = compile_criteria(tree(cond("status", "has_any", ["PAUSED"])), has_event=True).sql
        self.assertIn("(not coalesce(bool_or(upper(coalesce(_c.status, '')) = 'ACTIVE'), false) and "
                      "coalesce(bool_or(upper(coalesce(_c.status, '')) = 'PAUSED'), false))", sql)

    def test_dimension_conditions_of_a_level_share_one_scan(self):
        """Cada `select ... from ads _c` refaz o "quem pertence ao periodo" (~0,6 s com 10
        packs no lab). Uma por condicao levou seis condicoes a 7,3 s, contra o teto de
        10 s do sandbox; juntas, custam uma varredura."""
        c = compile_criteria(tree(cond("impressions", ">", 3000), cond("status", "has_any", ["ACTIVE"]),
                                  cond("tags", "is_empty", None), cond("campaign_name", "contains", "a"),
                                  cond("active_count", ">=", 2), cond("meta_created_time", ">", "2026-01-01")),
                             has_event=True)
        self.assertEqual(c.sql.count("from ads _c"), 1, c.sql)
        # grupo aninhado so de dimensao sobe e junta com o nivel de cima (OU dentro de E)
        c = compile_criteria(tree(cond("ctr", ">", 1), {"type": "group", "logic": "OR", "conditions": [
            cond("status", "has_none", ["ACTIVE"]), cond("pack_ids", "has_any", ["p1"])]}), has_event=True)
        self.assertEqual(c.sql.count("from ads _c"), 1, c.sql)
        self.assertIn(" or ", c.sql)

    def test_period_counts_delivered_and_inventory_variations(self):
        """A regra da tela (v155): a variacao conta se ENTREGOU no periodo ou se estava
        ENTREGAVEL nele. Sem o inventario, a variacao ativa que nao gastou sumia (no lab,
        36 criativos ativos contra 42 da tela)."""
        from datetime import date
        sql = compile_criteria(tree(cond("status", "is_active", None)), has_event=True,
                               period=(date(2026, 8, 1), date(2026, 8, 31))).sql
        self.assertIn("_d.dia between '2026-08-01'::date and '2026-08-31'::date", sql)
        self.assertIn("_c.ativo_de <= '2026-08-31'::date and _c.ativo_ate >= '2026-08-01'::date", sql)
        # contagem de ativos pela mesma regra, agrupada por criativo em `ads`
        sql = compile_criteria(tree(cond("active_count", "<", 3)), has_event=True,
                               period=(date(2026, 8, 1), date(2026, 8, 31))).sql
        self.assertIn("group by _c.anuncio having ((count(distinct _c.ad_id) filter", sql)
        self.assertIn("_c.ativo_de", sql)

    def test_unknown_dimension_field_is_unsupported_not_guessed(self):
        criteria.DIMENSION_FIELD_LABELS["campo_novo"] = "campo novo"
        try:
            c = compile_criteria(tree(cond("campo_novo", "contains", "x")), has_event=True)
        finally:
            del criteria.DIMENSION_FIELD_LABELS["campo_novo"]
        self.assertEqual((c.status, c.unsupported_fields), ("unsupported", ["campo novo"]))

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
        faltando = keys - set(criteria.metric_specs()) - set(criteria.NOT_IN_CHAT_METRICS)
        self.assertEqual(faltando, set(), f"campo de metrica da tela sem formula no dicionario: {faltando}")


if __name__ == "__main__":
    unittest.main()
