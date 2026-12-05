"""Ferramentas de widget do chat (fases 2 e 3): ficha/comparação (show_ads), vídeo
(show_video), gráfico por dia (chart_series), e o que mudou na list_ads (pastilhas padrão,
miniatura). O SQL de cada uma foi rodado no lab; aqui se cobre a montagem do widget."""
from __future__ import annotations

import asyncio
import json
import unittest
from datetime import date
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from app.services.chat import chart_tool, list_ads_tool, media, sandbox, show_ads_tool, show_video_tool, widgets
from app.services.chat.scope import ChatScope, ScopePack
from app.services.chat.tools import DATA_FRAME, ToolOutcome

SCOPE = ChatScope(actor_id="u1", token="tok", packs=[ScopePack("p1", "u1", "dono", "Pack 1", date(2026, 11, 1), date(2026, 11, 30))],
                  missing_pack_ids=[], action_key="conversion:lead", conv_key_id=1, mql_cut=None,
                  fence_start=date(2026, 11, 1), fence_stop=date(2026, 11, 30))
PERIOD = {"inicio": "2026-11-01", "fim": "2026-11-30"}


class _Seq:
    """Sandbox falso: devolve as respostas na ordem das consultas."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    async def __call__(self, sql, token, params=None):
        self.calls.append((sql, params))
        return sandbox.QueryResult(self.answers.pop(0) if self.answers else [], None, 1)


def _run(module, inp, *answers, thumbs=None, segs=None):
    fake = _Seq(*answers)

    async def _thumbs(sb, owners, ids):
        return {i: f"https://x/{i}.webp" for i in ids} if thumbs is None else thumbs

    async def _segs(sb, owners, name):
        return segs

    with mock.patch.object(sandbox, "run_query", fake), mock.patch.object(media, "thumbnails", _thumbs), \
            mock.patch.object(media, "transcript_segments", _segs):
        out = asyncio.run(module.execute(SCOPE, object(), {**PERIOD, **inp}, ToolOutcome))
    return out, fake.calls


class TestShowAds(unittest.TestCase):
    def test_ficha_com_mql_traz_o_periodo_inteiro_e_a_miniatura(self):
        rows = [{"nome": None, "_todos": 1, "spend": 1000.0, "cpmql": 50.0, "cpr": 10.0, "hook": 0.3, "moeda": "BRL"},
                {"nome": "A", "_todos": 0, "spend": 200.0, "cpmql": 80.0, "cpr": 9.0, "hook": 0.45, "moeda": "BRL"}]
        o, calls = _run(show_ads_tool, {"anuncios": ["A", "Fantasma"]}, rows, [{"anuncio": "A", "ad_id": "11"}],
                        [{"anuncio": "A", "ativo": True, "tipo_midia": "video"}])
        self.assertTrue(o.ok, o.error)
        self.assertIn("grouping sets ((anuncio), ())", calls[0][0])
        w = o.widget
        self.assertEqual([m["campo"] for m in w["metricas"]], show_ads_tool.WITH_MQL)
        self.assertEqual([m["melhor"] for m in w["metricas"][:4]], [None, "menor", "menor", "maior"])
        a = w["anuncios"][0]
        self.assertEqual((a["nome"], a["ad_id"], a["thumb"], a["ativo"]), ("A", "11", "https://x/11.webp", True))
        self.assertEqual((a["valores"]["hook"], w["media"]["hook"], w["media"]["cpmql"]), (45.0, 30.0, 50.0))
        self.assertIn("Fantasma", o.payload["nota"])            # sem entrega: dito, não inventado
        regras = json.loads(parse_qs(urlsplit(w["ver_no_manager"]).query)["regras"][0])
        self.assertEqual(regras["conditions"][0], {"type": "condition", "field": "ad_name", "operator": "equals", "value": "A"})
        self.assertTrue(o.tool_result_content().startswith(DATA_FRAME))

    def test_sem_corte_de_mql_o_cpmql_sai(self):
        rows = [{"nome": None, "_todos": 1, "spend": 1.0, "cpmql": None},
                {"nome": "A", "_todos": 0, "spend": 1.0}, {"nome": "B", "_todos": 0, "spend": 2.0}]
        o, _ = _run(show_ads_tool, {"anuncios": ["A", "B"]}, rows, [], [])
        self.assertEqual([m["campo"] for m in o.widget["metricas"]], show_ads_tool.WITHOUT_MQL)
        self.assertNotIn("ad_id", o.widget["anuncios"][0])     # sem variação achada, sem miniatura

    def test_nenhum_com_entrega_e_erro(self):
        o, _ = _run(show_ads_tool, {"anuncios": ["X"]}, [{"nome": None, "_todos": 1}])
        self.assertFalse(o.ok)
        self.assertIn("X", o.error)


class TestShowVideo(unittest.TestCase):
    def test_transcricao_vem_com_as_frases(self):
        segs = [{"s": 0, "texto": "Oi."}, {"s": 65, "texto": "Tchau."}]
        o, _ = _run(show_video_tool, {"anuncio": "V", "modo": "transcricao"},
                    [{"spend": 10.0, "plays": 100, "hook": 0.5, "hold_rate": 0.1, "video": True}],
                    [{"anuncio": "V", "ad_id": "7"}], segs=segs)
        self.assertTrue(o.ok, o.error)
        self.assertEqual((o.widget["segmentos"], o.widget["hook"], o.widget["ad_id"]), (segs, 50.0, "7"))
        self.assertEqual(o.payload["frases"], ["0:00 Oi.", "1:05 Tchau."])

    def test_imagem_sem_entrega_e_sem_transcricao_viram_erro(self):
        for inp, row, segs in (({"modo": "retencao"}, {"spend": 5.0, "video": False}, None),
                               ({"modo": "retencao"}, {"spend": None, "plays": None, "video": True}, None),
                               ({"modo": "transcricao"}, {"spend": 5.0, "video": True}, None),
                               ({"modo": "outro"}, {"spend": 5.0, "video": True}, None)):
            o, _ = _run(show_video_tool, {"anuncio": "V", **inp}, [row], [], segs=segs)
            self.assertFalse(o.ok, inp)


class TestChart(unittest.TestCase):
    def test_dias_do_periodo_e_os_dois_totais(self):
        rows = [{"dia": "2026-10-20", "_total": 0, "cpr": 99.0},          # período anterior: fica fora
                {"dia": "2026-11-02", "_total": 0, "cpr": 12.0},
                {"dia": "2026-11-01", "_total": 0, "cpr": 10.0},
                {"dia": None, "atual": True, "_total": 1, "cpr": 11.0, "moeda": "BRL"},
                {"dia": None, "atual": False, "_total": 1, "cpr": 20.0}]
        o, calls = _run(chart_tool, {"metricas": ["cpr"]}, rows)
        self.assertTrue(o.ok, o.error)
        sql, params = calls[0]
        self.assertIn("grouping sets ((dia), ((dia >= $1::date)))", sql)
        self.assertEqual(params[2], date(2026, 10, 2))                     # anterior de mesmo tamanho (30 dias)
        w = o.widget
        self.assertEqual((w["formato"], [p["dia"] for p in w["pontos"]]), ("linha", ["2026-11-01", "2026-11-02"]))
        self.assertEqual((w["periodo"], w["anterior"], w["moeda"]), ({"cpr": 11.0}, {"cpr": 20.0}, "BRL"))

    def test_painel_e_limites(self):
        o, calls = _run(chart_tool, {"metricas": ["spend", "hook"], "anuncios": ["A"]},
                        [{"dia": "2026-11-01", "_total": 0, "spend": 1.0, "hook": 0.2}])
        self.assertEqual((o.widget["formato"], o.widget["pontos"][0]["hook"]), ("painel", 20.0))
        self.assertIn("anuncio = any($4::text[])", calls[0][0])
        for inp in ({"metricas": ["lucro"]}, {"metricas": []}):
            o, calls = _run(chart_tool, inp)
            self.assertFalse(o.ok, inp)
            self.assertEqual(calls, [])


class TestListAdsPastilhas(unittest.TestCase):
    def test_com_mql_fica_o_cpmql_e_a_linha_ganha_miniatura(self):
        rows = [{"nome": "A", "moeda": "BRL", "hook": 0.5, "spend": 10.0, "cpmql": 5.0, "cpr": 2.0, "_total": 1, "_pos": 1}]
        with mock.patch.object(list_ads_tool, "load_criteria", lambda sb, uid: None):
            o, _ = _run(list_ads_tool, {"ordenar_por": "hook"}, rows, [{"anuncio": "A", "ad_id": "9"}])
        self.assertTrue(o.ok, o.error)
        self.assertEqual([c["campo"] for c in o.widget["colunas"]], ["hook", "spend", "cpmql", "website_ctr"])
        self.assertEqual((o.widget["linhas"][0]["ad_id"], o.widget["linhas"][0]["thumb"]), ("9", "https://x/9.webp"))
        self.assertNotIn("thumb", o.payload["linhas"][0])     # URL não vai para o modelo

    def test_barras_traz_a_media(self):
        rows = [{"nome": "A", "moeda": "BRL", "cpr": 5.0, "spend": 10.0, "_total": 1, "_pos": 1}]
        with mock.patch.object(list_ads_tool, "load_criteria", lambda sb, uid: None):
            o, _ = _run(list_ads_tool, {"ordenar_por": "cpr", "formato": "barras"}, rows, [], [{"v": 7.5}])
        self.assertEqual((o.widget["formato"], o.widget["media"], o.payload["media_do_periodo"]), ("barras", 7.5, 7.5))


class TestMedia(unittest.TestCase):
    def test_palavras_viram_frases_com_o_segundo_de_inicio(self):
        words = [{"text": "Você", "start": 0}, {"text": "perdeu?", "start": 900}, {"text": "Eu", "start": 3100},
                 {"text": "perdi.", "start": 3500}, {"text": "fim", "start": 7000}]
        self.assertEqual(media.segments(words), [{"s": 0, "texto": "Você perdeu?"}, {"s": 3, "texto": "Eu perdi."},
                                                 {"s": 7, "texto": "fim"}])
        long = [{"text": f"w{i}", "start": i * 100} for i in range(40)]
        self.assertEqual(len(media.segments(long)), 3)          # fala sem ponto ainda quebra em linhas
        self.assertEqual(media.segments(None), [])


class TestHistorico(unittest.TestCase):
    def test_widgets_novos_viram_texto(self):
        ficha = {"type": "anuncios", "metricas": [{"campo": "hook", "rotulo": "Hook", "tipo": "percent"}],
                 "anuncios": [{"nome": "A", "valores": {"hook": 40.0}}], "media": {"hook": 30.0}}
        self.assertIn("| A | 40.0% |", widgets.as_text(ficha))
        self.assertIn("| (período inteiro) | 30.0% |", widgets.as_text(ficha))
        serie = {"type": "serie", "metricas": [{"campo": "cpr", "rotulo": "CPR", "tipo": "money"}],
                 "pontos": [{"dia": "2026-11-01", "cpr": 3}], "periodo": {"cpr": 3}, "anterior": {}}
        self.assertIn("| 2026-11-01 | 3 |", widgets.as_text(serie))
        video = {"type": "video", "nome": "V", "hook": 50.0, "segmentos": [{"s": 61, "texto": "Oi"}]}
        self.assertIn("1:01 Oi", widgets.as_text(video))


if __name__ == "__main__":
    unittest.main()
