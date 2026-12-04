# -*- coding: utf-8 -*-
"""Conferência chat × Manager (app/services/chat/parity.py): a comparação pega o que deve.

A conferência de verdade roda em produção a cada deploy; aqui só a regra de comparação,
com linhas montadas à mão. Cada teste de divergência é uma sabotagem de uma linha que bate.
"""
import copy
import unittest

from app.services.chat import parity

KEY = "action:lead"

RPC = {
    "Video A": {
        "spend": 100.0, "impressions": 1000, "clicks": 50, "inline_link_clicks": 40, "lpv": 20, "plays": 500,
        "video_total_thruplays": 100, "reach": 800, "conversions": {KEY: 5}, "hook": 0.3, "hold_rate": 0.1,
        "video_watched_p50": 40, "video_watched_p75": 20, "scroll_stop": 0.2, "frequency": 1.25, "ctr": 0.05,
        "website_ctr": 0.04, "connect_rate": 0.5, "cpm": 100.0, "leadscore_histogram": {"80": 3, "20": 2},
        "media_type": "video",
    },
    "Imagem B": {
        "spend": 50.0, "impressions": 500, "clicks": 10, "inline_link_clicks": 5, "lpv": 0, "plays": 0,
        "video_total_thruplays": 0, "reach": 400, "conversions": {}, "hook": 0, "hold_rate": 0,
        "video_watched_p50": 0, "video_watched_p75": 0, "scroll_stop": 0, "frequency": 1.0, "ctr": 0.02,
        "website_ctr": 0.01, "connect_rate": 0, "cpm": 100.0, "leadscore_histogram": {}, "media_type": "image",
    },
    "So inventario": {"spend": 0, "impressions": 0, "clicks": 0, "plays": 0, "lpv": 0, "reach": 0},
}
VIEW = {
    "Video A": {
        "tipo": "video", "spend": 100.0, "impressions": 1000, "clicks": 50, "inline_link_clicks": 40, "lpv": 20,
        "plays": 500, "thruplays": 100, "reach": 800, "resultados": 5, "hook_wsum": 150.0, "hold_wsum": 50.0,
        "p50_wsum": 20000.0, "p75_wsum": 10000.0, "scroll_stop_wsum": 100.0, "freq_wsum": 1250.0,
        "leads": 5, "leadscore_soma": 280.0, "mql": 3,
    },
    "Imagem B": {
        "tipo": "image", "spend": 50.0, "impressions": 500, "clicks": 10, "inline_link_clicks": 5, "lpv": 0,
        "plays": None, "thruplays": None, "reach": 400, "resultados": 0, "hook_wsum": None, "hold_wsum": None,
        "p50_wsum": None, "p75_wsum": None, "scroll_stop_wsum": None, "freq_wsum": 500.0,
        "leads": 0, "leadscore_soma": 0, "mql": 0,
    },
}
SUMS = {"spend": 150.0, "results": 5}


def _cmp(rpc=RPC, view=VIEW, cut=50.0, sums=SUMS):
    return parity.compare(rpc, view, action_key=KEY, mql_cut=cut, header_sums=sums)


class TestCompare(unittest.TestCase):
    def test_linhas_iguais_nao_divergem(self):
        self.assertEqual(_cmp(), [])

    def _sabotage(self, where, row, field, value):
        data = copy.deepcopy(RPC if where == "rpc" else VIEW)
        data[row][field] = value
        return _cmp(rpc=data) if where == "rpc" else _cmp(view=data)

    def test_cada_metrica_divergente_aparece(self):
        for field, value, metric in (
            ("spend", 101.0, "spend"), ("clicks", 51, "clicks"), ("resultados", 4, "results"),
            ("hook_wsum", 151.0, "hook"), ("p50_wsum", 21000.0, "video_watched_p50"),
            ("freq_wsum", 1300.0, "frequency"), ("leads", 6, "leads"), ("mql", 2, "mql"),
        ):
            bad = self._sabotage("view", "Video A", field, value)
            self.assertIn(metric, {b[1] for b in bad}, field)

    def test_mql_sem_corte_tem_de_vir_nulo_no_chat(self):
        self.assertIn("mql", {b[1] for b in _cmp(cut=None)})
        view = copy.deepcopy(VIEW)
        for v in view.values():
            v["mql"] = None
        self.assertEqual(_cmp(view=view, cut=None), [])

    def test_imagem_com_video_no_chat_ou_na_tela(self):
        self.assertIn("plays", {b[1] for b in self._sabotage("view", "Imagem B", "plays", 30)})
        self.assertIn("plays", {b[1] for b in self._sabotage("rpc", "Imagem B", "plays", 30)})

    def test_lista(self):
        # Só na tela com número (e não só inventário zerado) e só no chat: os dois aparecem.
        self.assertIn("lista", {b[1] for b in self._sabotage("rpc", "So inventario", "spend", 9.0)})
        view = copy.deepcopy(VIEW)
        view["Fantasma"] = copy.deepcopy(VIEW["Video A"])
        self.assertIn("lista", {b[1] for b in _cmp(view=view)})

    def test_tipo_de_midia_e_totais(self):
        self.assertIn("tipo_midia", {b[1] for b in self._sabotage("rpc", "Video A", "media_type", "image")})
        self.assertIn("spend", {b[1] for b in _cmp(sums={"spend": 151.0, "results": 5}) if b[0] == "TOTAL"})


if __name__ == "__main__":
    unittest.main()
