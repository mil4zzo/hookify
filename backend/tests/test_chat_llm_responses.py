# -*- coding: utf-8 -*-
"""Responses API da OpenAI (CHAT_PROVIDER=openai): ferramentas COM raciocinio.

A propriedade que importa e a do raciocinio atravessar as voltas: o item de
raciocinio criptografado que o modelo produziu antes de pedir uma consulta tem de
voltar na chamada seguinte, ANTES da chamada de ferramenta que ele gerou e do
resultado dela. Se isso quebrar, nada da erro na tela — o modelo so fica mais
burro a cada consulta. Por isso a ida e volta e testada inteira.
"""
import asyncio
import json
import unittest
from unittest import mock

from app.core import config
from app.services.chat import llm_client
from app.services.chat.llm_client import OPENAI_ITEMS, _input_responses, _tools_responses, parse_responses

RESPOSTA_COM_CONSULTA = {
    "status": "completed",
    "output": [
        {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "gAAA-segredo"},
        {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
         "content": [{"type": "output_text", "text": "Vou consultar o gasto."}]},
        {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "run_query", "status": "completed",
         "arguments": '{"sql": "select 1", "purpose": "gasto"}'},
    ],
    "usage": {"input_tokens": 1000, "output_tokens": 300, "input_tokens_details": {"cached_tokens": 700},
              "output_tokens_details": {"reasoning_tokens": 200}},
}


class TestParse(unittest.TestCase):
    def test_text_tool_call_usage_and_raw_items(self):
        r = parse_responses(RESPOSTA_COM_CONSULTA)
        self.assertEqual(r.stop_reason, "tool_use")
        self.assertEqual(r.text, "Vou consultar o gasto.")
        self.assertEqual((r.tool_uses[0].id, r.tool_uses[0].name), ("call_1", "run_query"))
        self.assertEqual(r.tool_uses[0].input["sql"], "select 1")
        # entrada sem cache + cache; raciocinio ja dentro da saida
        self.assertEqual((r.usage.input_tokens, r.usage.cache_read_input_tokens, r.usage.output_tokens), (300, 700, 300))
        # o bloco opaco guarda os itens CRUS, na ordem, com o raciocinio criptografado
        raw = [b for b in r.content if b["type"] == OPENAI_ITEMS][0]["items"]
        self.assertEqual([i["type"] for i in raw], ["reasoning", "message", "function_call"])
        self.assertEqual(raw[0]["encrypted_content"], "gAAA-segredo")

    def test_stop_reasons_and_broken_arguments(self):
        fim = parse_responses({"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "Pronto."}]}]})
        self.assertEqual((fim.stop_reason, fim.text), ("end_turn", "Pronto."))
        cortado = parse_responses({"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
                                   "output": [{"type": "reasoning", "id": "rs_9", "summary": []}]})
        self.assertEqual((cortado.stop_reason, cortado.text), ("max_tokens", ""))   # pensou e nao chegou a escrever
        quebrado = parse_responses({"status": "completed", "output": [
            {"type": "function_call", "call_id": "c", "name": "run_query", "arguments": "{nao e json"}]})
        self.assertEqual(quebrado.tool_uses[0].input, {})


class TestInput(unittest.TestCase):
    def test_round_trip_keeps_reasoning_before_the_call_and_its_output(self):
        """O que o loop faz: resposta -> turno do assistente -> tool_result -> proxima chamada."""
        reply = parse_responses(RESPOSTA_COM_CONSULTA)
        mensagens = [
            {"role": "user", "content": [{"type": "text", "text": "Quanto gastei?"}]},
            {"role": "assistant", "content": reply.content},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "call_1", "content": '{"rows": [{"s": 10}]}',
                 "is_error": False, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": "Responda agora."},
            ]},
        ]
        itens = _input_responses(mensagens)
        tipos = [i.get("type", "msg:" + i.get("role", "")) for i in itens]
        self.assertEqual(tipos, ["msg:user", "reasoning", "message", "function_call", "function_call_output", "msg:user"])
        self.assertEqual(itens[1]["encrypted_content"], "gAAA-segredo")      # o raciocinio voltou
        self.assertEqual(itens[4]["call_id"], "call_1")                       # resultado ligado a chamada
        self.assertEqual(itens[5]["content"], "Responda agora.")              # texto do loop DEPOIS do resultado
        # os blocos text/tool_use nao sao reenviados em dobro
        self.assertEqual(sum(1 for i in itens if i.get("type") == "function_call"), 1)
        self.assertNotIn("cache_control", json.dumps(itens))

    def test_history_text_only_and_reconstructed_call(self):
        itens = _input_responses([
            {"role": "user", "content": [{"type": "text", "text": "a"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "b"},
                                              {"type": "tool_use", "id": "t1", "name": "get_creatives",
                                               "input": {"anuncios": ["X"]}}]},
        ])
        self.assertEqual(itens[0], {"role": "user", "content": "a"})
        self.assertEqual(itens[1], {"role": "assistant", "content": "b"})
        self.assertEqual(itens[2]["type"], "function_call")
        self.assertEqual(json.loads(itens[2]["arguments"]), {"anuncios": ["X"]})

    def test_tools_are_flat(self):
        t = _tools_responses([{"name": "run_query", "description": "d", "input_schema": {"type": "object"}}])
        self.assertEqual(t, [{"type": "function", "name": "run_query", "description": "d",
                              "parameters": {"type": "object"}}])


class TestClient(unittest.TestCase):
    def setUp(self):
        try:
            import openai  # noqa: F401
        except ImportError:  # pragma: no cover
            self.skipTest("sem SDK da OpenAI")

    def _run(self, **kw):
        client = llm_client.OpenAIResponsesLLMClient(api_key="k", model="gpt-5.6-terra")
        seen = {}

        async def fake(**payload):
            seen.update(payload)
            return RESPOSTA_COM_CONSULTA

        with mock.patch.object(client._client.responses, "create", fake):
            r = asyncio.run(client.complete(**kw))
        return r, seen

    def test_payload_shape(self):
        with mock.patch.object(config, "CHAT_OPENAI_REASONING_EFFORT", "medium"), \
                mock.patch.object(config, "CHAT_OPENAI_MAX_OUTPUT_TOKENS", 16000):
            r, seen = self._run(system=[{"type": "text", "text": "regras"}, {"type": "text", "text": "setup"}],
                                tools=[{"name": "run_query", "description": "d", "input_schema": {"type": "object"}}],
                                messages=[{"role": "user", "content": [{"type": "text", "text": "oi"}]}],
                                max_tokens=4000)
        self.assertEqual(r.stop_reason, "tool_use")
        self.assertEqual(seen["model"], "gpt-5.6-terra")
        self.assertEqual(seen["instructions"], "regras\n\nsetup")
        self.assertEqual(seen["reasoning"], {"effort": "medium"})
        self.assertIs(seen["store"], False)                                  # nada guardado na OpenAI
        self.assertEqual(seen["include"], ["reasoning.encrypted_content"])
        self.assertEqual(seen["max_output_tokens"], 16000)                   # espaco para pensar
        self.assertEqual(seen["tool_choice"], "auto")
        self.assertEqual(seen["tools"][0]["name"], "run_query")

    def test_forced_final_turn_and_no_effort(self):
        with mock.patch.object(config, "CHAT_OPENAI_REASONING_EFFORT", ""):
            _, seen = self._run(system=[], tools=[{"name": "t", "description": "", "input_schema": {}}],
                                messages=[], max_tokens=50_000, tool_choice={"type": "none"})
        self.assertEqual(seen["tool_choice"], "none")
        self.assertNotIn("reasoning", seen)            # vazio = padrao do modelo
        self.assertNotIn("instructions", seen)
        self.assertGreaterEqual(seen["max_output_tokens"], 50_000)

    def test_api_error_becomes_llm_error(self):
        import openai

        client = llm_client.OpenAIResponsesLLMClient(api_key="k", model="m")

        async def boom(**kw):
            raise openai.APIConnectionError(request=mock.Mock())

        with mock.patch.object(client._client.responses, "create", boom):
            with self.assertRaises(llm_client.LLMError):
                asyncio.run(client.complete(system=[], tools=[], messages=[], max_tokens=10))


class TestActiveModel(unittest.TestCase):
    def test_follows_provider(self):
        with mock.patch.object(config, "CHAT_PROVIDER", "openai"), mock.patch.object(config, "CHAT_OPENAI_MODEL", "gpt-x"):
            self.assertEqual(llm_client.active_model_name(), "gpt-x")
        with mock.patch.object(config, "CHAT_PROVIDER", "anthropic"), mock.patch.object(config, "CHAT_MODEL", "claude-y"):
            self.assertEqual(llm_client.active_model_name(), "claude-y")


if __name__ == "__main__":
    unittest.main()
