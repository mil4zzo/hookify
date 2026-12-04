# -*- coding: utf-8 -*-
"""O dicionario de metricas do chat e o registro da tela sao o MESMO conjunto.

`frontend/lib/metrics/definitions.ts` alimenta os tooltips; o `.md` alimenta o
prompt. Metrica criada/renomeada num lado e nao no outro = o modelo fala de
algo que a tela nao mostra (ou vice-versa) — e o pior bug possivel do chat e
"a tela diz X, o chat diz Y". `score` fica de fora de proposito: e uma nota
composta do Explorer, nao deriva do rollup.
"""
import re
from pathlib import Path

import unittest

ROOT = Path(__file__).resolve().parents[2]
TS = ROOT / "frontend" / "lib" / "metrics" / "definitions.ts"
MD = ROOT / "backend" / "app" / "services" / "chat" / "metrics_dictionary.md"
from app.services.chat.criteria import NOT_IN_CHAT_METRICS

# score: nota do Explorer; NOT_IN_CHAT_METRICS: economia do lead, so pela ferramenta get_lead_economics (sem secao de formula no .md)
EXCLUDED = {"score", *NOT_IN_CHAT_METRICS}


def _registry_keys() -> set:
    src = TS.read_text(encoding="utf-8")
    m = re.search(r"export type MetricKey\s*=\s*(.*?);", src, flags=re.S)
    assert m, "bloco `export type MetricKey =` nao encontrado em definitions.ts"
    return set(re.findall(r'"([a-z0-9_]+)"', m.group(1)))


def _dictionary_sections() -> dict:
    md = MD.read_text(encoding="utf-8")
    parts = re.split(r"^### ([a-z0-9_]+)\s*$", md, flags=re.M)
    # parts = [preambulo, key1, body1, key2, body2, ...]
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


class TestDictionaryMatchesRegistry(unittest.TestCase):
    def test_same_key_set(self) -> None:
        expected = _registry_keys() - EXCLUDED
        got = set(_dictionary_sections())
        self.assertEqual(
            got, expected,
            f"faltam no .md: {sorted(expected - got)}; sobram no .md: {sorted(got - expected)}",
        )

    def test_dictionary_is_not_dockerignored(self) -> None:
        """backend/.dockerignore exclui *.md; sem a excecao o prompt quebra so em
        producao (FileNotFoundError na imagem) e nenhum teste local ve."""
        rules = (ROOT / "backend" / ".dockerignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("!app/services/chat/metrics_dictionary.md", [r.strip() for r in rules])
        self.assertTrue(MD.exists())

    def test_every_metric_has_a_sum_formula(self) -> None:
        for key, body in _dictionary_sections().items():
            self.assertIn("Fórmula:", body, f"{key}: sem Fórmula")
            self.assertIn("sum(", body, f"{key}: formula nao agrega (toda razao e soma sobre soma)")

    def test_ratios_guard_zero_denominator(self) -> None:
        for key, body in _dictionary_sections().items():
            formula = re.search(r"Fórmula: ([^`]+)`", body)
            self.assertIsNotNone(formula, key)
            f = formula.group(1)
            if "/" in f:
                self.assertIn("nullif(", f, f"{key}: divisao sem nullif (denominador zero viraria erro)")

    def test_video_metrics_flagged(self) -> None:
        src = TS.read_text(encoding="utf-8")
        video_keys = set()
        for block in re.split(r"\n\s*\},\s*\n", src):
            k = re.search(r'key:\s*"([a-z0-9_]+)"', block)
            if k and "requiresVideo: true" in block:
                video_keys.add(k.group(1))
        sections = _dictionary_sections()
        for key in video_keys - EXCLUDED:
            self.assertIn("`vídeo`", sections[key], f"{key}: requiresVideo no registro, sem marca `vídeo` no .md")


if __name__ == "__main__":
    unittest.main()
