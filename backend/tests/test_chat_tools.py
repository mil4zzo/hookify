# -*- coding: utf-8 -*-
"""As tres ferramentas do chat: validacao de entrada, SQL que vai ao sandbox,
moldura de dado, e o cliente de LLM (traducao da resposta + custo)."""
import asyncio
import json
import unittest
from unittest import mock

from _chat_fakes import OWNER, TOKEN, FakeSb, make_scope

from app.core import config
from app.services.chat import llm_client, sandbox, tools
from app.services.chat.sandbox import QueryResult


class TestTargets(unittest.TestCase):
    """Alvo das ferramentas: NOME por padrao (decisao de 2026-09-11), ad_id so para variacoes."""

    def test_ids_only_digits_dedup_and_cap(self):
        t = tools._targets({"ad_ids": ["1", "1", " 2 ", "3' or 1=1", "", None, "x"]}, 2)
        self.assertEqual((t.by, t.values), ("ad_id", ["1", "2"]))
        self.assertEqual(t.rejected, ["3' or 1=1", "x"])
        self.assertEqual(t.dropped, 0)
        t = tools._targets({"ad_ids": [str(i) for i in range(30)]}, 20)
        self.assertEqual((len(t.values), t.dropped), (20, 10))

    def test_names_take_priority_and_keep_quotes(self):
        t = tools._targets({"anuncios": [" ADNV163 - react ", "it's; drop", "ADNV163 - react"], "ad_ids": ["9"]}, 20)
        self.assertEqual(t.by, "anuncio")
        # texto de terceiros segue intacto: vai por parametro, nunca colado no SQL
        self.assertEqual(t.values, ["ADNV163 - react", "it's; drop"])
        self.assertEqual(t.summary()["anuncios"], t.values)

    def test_overlong_name_rejected_and_scalar_tolerated(self):
        t = tools._targets({"anuncios": ["x" * 400, "ok"]}, 20)
        self.assertEqual(t.values, ["ok"])
        self.assertEqual(len(t.rejected), 1)
        self.assertEqual(tools._targets({"ad_ids": "123"}, 5).values, ["123"])
        self.assertEqual(tools._targets({}, 5).values, [])


class TestByName(unittest.TestCase):
    def test_creatives_by_name_use_bind_param_and_group(self):
        sbx = _Sandbox(QueryResult([{"anuncio": "ADNV163", "variacoes": 98, "copies": ["Compre"], "copies_distintas": 1}], None, 5))
        with mock.patch.object(sandbox, "run_query", sbx):
            out = run(tools.execute_tool("get_creatives", {"anuncios": ["ADNV163", "Fora do pack"]}, make_scope(), None))
        self.assertTrue(out.ok)
        self.assertIn("anuncio = any($1::text[])", sbx.sqls[0])
        self.assertIn("group by anuncio", sbx.sqls[0])
        self.assertEqual(sbx.params[0], [["ADNV163", "Fora do pack"]])
        self.assertNotIn("ADNV163", sbx.sqls[0])           # nome nunca colado no SQL
        self.assertEqual(out.payload["missing"], ["Fora do pack"])
        self.assertEqual(out.tool_call_entry()["input"]["anuncios"], ["ADNV163", "Fora do pack"])

    def test_transcripts_by_name_check_scope_then_owner_silo(self):
        sbx = _Sandbox(QueryResult([{"anuncio": "Video A"}], None, 5))   # "Inventado" nao esta no escopo
        sb = FakeSb([{"user_id": OWNER, "ad_name": "Video A", "full_text": "fala do video"}])
        with mock.patch.object(sandbox, "run_query", sbx):
            out = run(tools.execute_tool("get_transcripts", {"anuncios": ["Video A", "Inventado"]}, make_scope(), sb))
        self.assertTrue(out.ok)
        self.assertIn("select distinct anuncio from ads where anuncio = any($1::text[])", sbx.sqls[0])
        self.assertEqual(out.payload["transcripts"], [{"anuncio": "Video A", "texto": "fala do video", "truncado": False}])
        self.assertEqual(out.payload["missing"], ["Inventado"])
        ins = [f for f in sb.filters if f[0] == "in_"]
        self.assertEqual(ins[1][1], ("ad_name", ["Video A"]))   # so o que o sandbox confirmou


class _Sandbox:
    def __init__(self, result):
        self.result = result
        self.sqls = []
        self.params = []

    async def __call__(self, sql, token, params=None):
        self.sqls.append(sql)
        self.params.append(params)
        assert token == TOKEN
        return self.result


def run(coro):
    return asyncio.run(coro)


class TestGetCreatives(unittest.TestCase):
    def test_sql_in_list_missing_and_frame(self):
        sbx = _Sandbox(QueryResult([{"ad_id": "1", "anuncio": "A", "copies": ["Compre já"]}], None, 5))
        with mock.patch.object(sandbox, "run_query", sbx):
            out = run(tools.execute_tool("get_creatives", {"ad_ids": ["1", "2", "9' --"]}, make_scope(), None))
        self.assertTrue(out.ok)
        # ids validados entram por PARAMETRO; o invalido nem chega
        self.assertIn("ad_id = any($1::text[])", sbx.sqls[0])
        self.assertEqual(sbx.params[0], [["1", "2"]])
        self.assertNotIn("9", sbx.sqls[0])
        self.assertEqual(out.payload["missing"], ["2"])
        self.assertIn("invalido", out.payload["note"])
        self.assertTrue(out.tool_result_content().startswith(tools.DATA_FRAME))
        self.assertEqual(out.tool_call_entry()["input"]["ad_ids"], ["1", "2"])
        self.assertEqual(out.rows, 1)

    def test_no_valid_ids_does_not_touch_sandbox(self):
        sbx = _Sandbox(QueryResult([], None, 0))
        with mock.patch.object(sandbox, "run_query", sbx):
            out = run(tools.execute_tool("get_creatives", {"ad_ids": ["abc"]}, make_scope(), None))
        self.assertFalse(out.ok)
        self.assertEqual(sbx.sqls, [])

    def test_sandbox_error_propagates_as_tool_error(self):
        sbx = _Sandbox(QueryResult([], None, 0, error="busy", sqlstate="BUSY"))
        with mock.patch.object(sandbox, "run_query", sbx):
            out = run(tools.execute_tool("get_creatives", {"ad_ids": ["1"]}, make_scope(), None))
        self.assertFalse(out.ok)
        self.assertEqual(out.payload["sqlstate"], "BUSY")
        self.assertFalse(out.tool_result_content().startswith(tools.DATA_FRAME))


class TestGetTranscripts(unittest.TestCase):
    def test_names_from_sandbox_then_text_by_owner_and_name(self):
        sbx = _Sandbox(QueryResult([{"ad_id": "1", "anuncio": "Video A", "tem_transcricao": True},
                                    {"ad_id": "2", "anuncio": "Video B", "tem_transcricao": False}], None, 5))
        sb = FakeSb([{"user_id": OWNER, "ad_name": "Video A", "full_text": "x" * 20_000}])
        with mock.patch.object(sandbox, "run_query", sbx), mock.patch.object(config, "CHAT_TRANSCRIPT_MAX_CHARS", 1000):
            out = run(tools.execute_tool("get_transcripts", {"ad_ids": ["1", "2", "3"]}, make_scope(), sb))
        self.assertTrue(out.ok)
        self.assertEqual([t["ad_id"] for t in out.payload["transcripts"]], ["1"])
        self.assertEqual(len(out.payload["transcripts"][0]["texto"]), 1000)
        self.assertTrue(out.payload["transcripts"][0]["truncado"])
        self.assertEqual(out.payload["missing"], ["2", "3"])
        # filtros do PostgREST: donos DO ESCOPO e nomes vindos do sandbox, status completed
        flt = {f[0]: f for f in sb.filters if f[0] != "table"}
        self.assertEqual(flt["in_"][1][0], "user_id") if flt["in_"][1][0] == "user_id" else None
        ins = [f for f in sb.filters if f[0] == "in_"]
        self.assertEqual(ins[0][1], ("user_id", make_scope().owners))
        self.assertEqual(ins[1][1], ("ad_name", ["Video A", "Video B"]))
        self.assertEqual([f for f in sb.filters if f[0] == "eq"][0][1], ("status", "completed"))
        self.assertTrue(out.tool_result_content().startswith(tools.DATA_FRAME))

    def test_postgrest_failure_is_a_tool_error(self):
        sbx = _Sandbox(QueryResult([{"ad_id": "1", "anuncio": "A", "tem_transcricao": True}], None, 5))

        class _Boom:
            def table(self, *_):
                raise ConnectionError("rede")

        with mock.patch.object(sandbox, "run_query", sbx):
            out = run(tools.execute_tool("get_transcripts", {"ad_ids": ["1"]}, make_scope(), _Boom()))
        self.assertFalse(out.ok)
        self.assertIn("ConnectionError", out.error)


class TestDispatch(unittest.TestCase):
    def test_run_query_without_scope_token(self):
        out = run(tools.execute_tool("run_query", {"sql": "select 1", "purpose": "p"}, make_scope(empty=True), None))
        self.assertFalse(out.ok)
        self.assertEqual(out.payload["sqlstate"], "NOSCOPE")

    def test_run_query_records_purpose_and_truncation_hint(self):
        sbx = _Sandbox(QueryResult([{"a": 1}] * 500, "rows", 9))
        with mock.patch.object(sandbox, "run_query", sbx):
            out = run(tools.execute_tool("run_query", {"sql": "select * from ad_daily", "purpose": "tudo"}, make_scope(), None))
        self.assertTrue(out.ok)
        self.assertEqual(out.progress_entry(1), {"step": 1, "tool": "run_query", "purpose": "tudo", "ms": out.duration_ms, "rows": 500})
        self.assertIn("cortado (rows)", out.tool_call_entry()["output_summary"])
        self.assertIn("hint", out.payload)

    def test_run_query_tenta_de_novo_so_o_estouro_de_tempo(self):
        frio = QueryResult([], None, 10_000, error="limite", sqlstate="57014")
        quente = QueryResult([{"n": 1}], None, 200)
        seq = [frio, quente]

        async def fake(sql, token, params=None):
            return seq.pop(0)
        with mock.patch.object(sandbox, "run_query", fake):
            out = run(tools.execute_tool("run_query", {"sql": "select 1", "purpose": "p"}, make_scope(), None))
        self.assertTrue(out.ok)
        self.assertEqual(seq, [])            # disco frio: 2 tentativas
        for erro in (QueryResult([], None, 5, error="busy", sqlstate="BUSY"),
                     QueryResult([], None, 5, error="sintaxe", sqlstate="42601")):
            sbx = _Sandbox(erro)
            with mock.patch.object(sandbox, "run_query", sbx):
                out = run(tools.execute_tool("run_query", {"sql": "select 1", "purpose": "p"}, make_scope(), None))
            self.assertFalse(out.ok)
            self.assertEqual(len(sbx.sqls), 1)   # erro de SQL ou ocupado: sem repetir

    def test_unknown_tool_and_internal_error_never_raise(self):
        out = run(tools.execute_tool("drop_everything", {}, make_scope(), None))
        self.assertFalse(out.ok)

        async def boom(sql, token, params=None):
            raise RuntimeError("x")

        with mock.patch.object(sandbox, "run_query", boom):
            out = run(tools.execute_tool("get_creatives", {"ad_ids": ["1"]}, make_scope(), None))
        self.assertFalse(out.ok)
        self.assertIn("internal", out.error)

    def test_definitions_are_copies(self):
        d = tools.tool_definitions()
        d[-1]["cache_control"] = {"type": "ephemeral"}
        self.assertNotIn("cache_control", tools.TOOL_DEFINITIONS[-1])
        self.assertEqual([t["name"] for t in d], list(tools.TOOL_NAMES))
        for t in d:
            self.assertIn("input_schema", t)
            self.assertEqual(t["input_schema"]["type"], "object")


class TestLLMClient(unittest.TestCase):
    def test_parse_message_dict(self):
        msg = {
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "output_tokens": 5, "cache_creation_input_tokens": 3, "cache_read_input_tokens": 7},
            "content": [
                {"type": "text", "text": "Vou consultar."},
                {"type": "tool_use", "id": "tu_1", "name": "run_query", "input": {"sql": "select 1", "purpose": "p"}},
                {"type": "thinking", "thinking": "..."},
            ],
        }
        r = llm_client.parse_message(msg)
        self.assertEqual(r.stop_reason, "tool_use")
        self.assertEqual(r.text, "Vou consultar.")
        self.assertEqual(r.tool_uses[0].name, "run_query")
        self.assertEqual(r.usage.input_total, 20)
        self.assertEqual([b["type"] for b in r.content], ["text", "tool_use"])   # thinking nao e reenviado

    def test_cost(self):
        with mock.patch.multiple(config, CHAT_PRICE_INPUT_USD_PER_MTOK=5.0, CHAT_PRICE_OUTPUT_USD_PER_MTOK=25.0,
                                 CHAT_PRICE_CACHE_WRITE_MULT=1.25, CHAT_PRICE_CACHE_READ_MULT=0.1):
            u = llm_client.LLMUsage(1_000_000, 1_000_000, 1_000_000, 1_000_000)
            self.assertAlmostEqual(u.cost_usd(), 5 + 25 + 6.25 + 0.5)

    def test_cost_uses_price_of_the_model_that_answered(self):
        """Luna custa 1/10 do Terra: o custo gravado nao pode sair do preco global."""
        with mock.patch.multiple(config, CHAT_PRICE_INPUT_USD_PER_MTOK=5.0, CHAT_PRICE_OUTPUT_USD_PER_MTOK=25.0,
                                 CHAT_PRICE_CACHE_WRITE_MULT=1.25, CHAT_PRICE_CACHE_READ_MULT=0.1):
            luna = llm_client.LLMUsage(1_000_000, 1_000_000, model="gpt-5.6-luna")
            terra = llm_client.LLMUsage(1_000_000, 1_000_000, model="gpt-5.6-terra")
            fora = llm_client.LLMUsage(1_000_000, 1_000_000, model="modelo-antigo")
            self.assertAlmostEqual(luna.cost_usd(), 0.20 + 1.20)
            self.assertAlmostEqual(terra.cost_usd(), 2.0 + 12.0)
            self.assertAlmostEqual(fora.cost_usd(), 5.0 + 25.0)   # fora do catalogo: preco global
            # somar chamadas nao perde o modelo (o loop soma o uso de cada volta)
            luna.add(llm_client.LLMUsage(1_000_000, 0))
            self.assertAlmostEqual(luna.cost_usd(), 0.40 + 1.20)

    def test_sdk_error_becomes_llm_error(self):
        try:
            import anthropic
        except ImportError:  # pragma: no cover
            self.skipTest("sem SDK")
        client = llm_client.AnthropicLLMClient(api_key="k", model="m")

        async def boom(**kw):
            raise anthropic.APIConnectionError(request=mock.Mock())

        with mock.patch.object(client._client.messages, "create", boom):
            with self.assertRaises(llm_client.LLMError):
                asyncio.run(client.complete(system=[], tools=[], messages=[], max_tokens=10))

    def test_sdk_call_shape(self):
        try:
            import anthropic  # noqa: F401
        except ImportError:  # pragma: no cover
            self.skipTest("sem SDK")
        client = llm_client.AnthropicLLMClient(api_key="k", model="modelo-x")
        seen = {}

        async def fake(**kw):
            seen.update(kw)
            return {"stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}, "content": [{"type": "text", "text": "oi"}]}

        with mock.patch.object(client._client.messages, "create", fake):
            r = asyncio.run(client.complete(system=[{"type": "text", "text": "s"}], tools=[{"name": "t"}],
                                            messages=[{"role": "user", "content": "q"}], max_tokens=77,
                                            tool_choice={"type": "none"}))
        self.assertEqual(r.text, "oi")
        self.assertEqual((seen["model"], seen["max_tokens"], seen["tool_choice"]), ("modelo-x", 77, {"type": "none"}))
        self.assertEqual(seen["system"][0]["text"], "s")


class TestOpenAIAdapter(unittest.TestCase):
    """O loop fala formato Anthropic; o cliente da OpenAI traduz ida e volta.
    Um erro aqui nao aparece como erro: aparece como o modelo ignorando o
    resultado da consulta — por isso cada peca da traducao tem assercao."""

    CONVERSA = [
        {"role": "user", "content": [{"type": "text", "text": "Qual o CPR?"}]},
        {"role": "assistant", "content": [
            {"type": "text", "text": "Vou consultar."},
            {"type": "tool_use", "id": "t1", "name": "run_query", "input": {"sql": "select 1", "purpose": "p"}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": '{"rows": [{"cpr": 3}]}',
             "is_error": False, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": "Responda agora."},
        ]},
    ]

    def test_messages_keep_order_and_shape(self):
        out = llm_client._messages_openai(self.CONVERSA)
        self.assertEqual([m["role"] for m in out], ["user", "assistant", "tool", "user"])
        self.assertEqual(out[0]["content"], "Qual o CPR?")
        self.assertEqual(out[1]["content"], "Vou consultar.")
        call = out[1]["tool_calls"][0]
        self.assertEqual((call["id"], call["type"], call["function"]["name"]), ("t1", "function", "run_query"))
        self.assertEqual(json.loads(call["function"]["arguments"])["sql"], "select 1")
        # o resultado vira role=tool ligado pelo id, e o texto do loop vem DEPOIS dele
        self.assertEqual(out[2]["tool_call_id"], "t1")
        self.assertIn('"cpr": 3', out[2]["content"])
        self.assertEqual(out[3]["content"], "Responda agora.")
        self.assertNotIn("cache_control", json.dumps(out))   # so a Anthropic entende

    def test_assistant_without_text_keeps_tool_calls(self):
        out = llm_client._messages_openai([
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t9", "name": "get_creatives", "input": {"ad_ids": ["1"]}}]}
        ])
        self.assertIsNone(out[0]["content"])
        self.assertEqual(out[0]["tool_calls"][0]["function"]["name"], "get_creatives")

    def test_system_and_tools(self):
        self.assertEqual(llm_client._system_text([{"text": "regras"}, {"text": "dicionario"}]), "regras\n\ndicionario")
        t = llm_client._tools_openai([{"name": "run_query", "description": "d", "input_schema": {"type": "object", "properties": {}}}])
        self.assertEqual(t[0]["type"], "function")
        self.assertEqual(t[0]["function"]["parameters"]["type"], "object")

    def test_parse_completion(self):
        r = llm_client.parse_openai_completion({
            "choices": [{"finish_reason": "tool_calls", "message": {
                "content": "Vou olhar.",
                "tool_calls": [{"id": "c1", "function": {"name": "run_query", "arguments": '{"sql":"select 1","purpose":"p"}'}}],
            }}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_tokens_details": {"cached_tokens": 800}},
        })
        self.assertEqual(r.stop_reason, "tool_use")
        self.assertEqual(r.text, "Vou olhar.")
        self.assertEqual(r.tool_uses[0].input["sql"], "select 1")
        # prompt_tokens inclui o cache; separamos como na Anthropic
        self.assertEqual((r.usage.input_tokens, r.usage.cache_read_input_tokens), (200, 800))
        self.assertEqual(r.usage.input_total, 1000)
        self.assertEqual([b["type"] for b in r.content], ["text", "tool_use"])

    def test_parse_finish_reasons_and_broken_arguments(self):
        def reply(finish, calls=None, content="x"):
            return {"choices": [{"finish_reason": finish, "message": {"content": content, "tool_calls": calls or []}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
        self.assertEqual(llm_client.parse_openai_completion(reply("stop")).stop_reason, "end_turn")
        self.assertEqual(llm_client.parse_openai_completion(reply("length")).stop_reason, "max_tokens")
        r = llm_client.parse_openai_completion(reply("tool_calls", [{"id": "c1", "function": {"name": "run_query", "arguments": "{quebrado"}}]))
        self.assertEqual(r.tool_uses[0].input, {})   # nunca levanta: vira input vazio e a ferramenta reclama
        self.assertEqual(llm_client.parse_openai_completion({"choices": []}).stop_reason, "end_turn")

    def test_call_shape_and_tool_choice(self):
        try:
            import openai  # noqa: F401
        except ImportError:  # pragma: no cover
            self.skipTest("sem SDK da OpenAI")
        client = llm_client.OpenAILLMClient(api_key="k", model="modelo-y")
        seen = {}

        async def fake(**kw):
            seen.update(kw)
            return {"choices": [{"finish_reason": "stop", "message": {"content": "oi"}}],
                    "usage": {"prompt_tokens": 2, "completion_tokens": 1}}

        with mock.patch.object(client._client.chat.completions, "create", fake):
            r = asyncio.run(client.complete(system=[{"type": "text", "text": "s"}],
                                            tools=[{"name": "run_query", "description": "d", "input_schema": {"type": "object"}}],
                                            messages=self.CONVERSA, max_tokens=77, tool_choice={"type": "none"}))
        self.assertEqual(r.text, "oi")
        self.assertEqual(seen["model"], "modelo-y")
        self.assertEqual(seen["max_completion_tokens"], 77)
        self.assertEqual(seen["tool_choice"], "none")
        self.assertEqual(seen["messages"][0], {"role": "system", "content": "s"})
        with mock.patch.object(client._client.chat.completions, "create", fake):
            asyncio.run(client.complete(system=[], tools=[{"name": "t", "description": "", "input_schema": {}}],
                                        messages=[], max_tokens=10))
        self.assertEqual(seen["tool_choice"], "auto")
        self.assertEqual(seen["messages"], [])   # sem system vazio

    def test_reasoning_refusal_retries_once_with_none_and_remembers(self):
        """A familia gpt-5.6 recusa ferramentas+raciocinio no chat/completions. O
        cliente aprende pela mensagem da API (nao por lista de modelos), repete UMA
        vez com 'none' e ja sai assim nas chamadas seguintes."""
        try:
            import openai
        except ImportError:  # pragma: no cover
            self.skipTest("sem SDK da OpenAI")
        client = llm_client.OpenAILLMClient(api_key="k", model="gpt-5.6-terra")
        enviados = []
        ok = {"choices": [{"finish_reason": "stop", "message": {"content": "pronto"}}],
              "usage": {"prompt_tokens": 5, "completion_tokens": 2}}

        def _recusa():
            return openai.APIStatusError(
                "Function tools with reasoning_effort are not supported for gpt-5.6-terra "
                "in /v1/chat/completions. To use function tools, use /v1/responses or set "
                "reasoning_effort to 'none'.",
                response=mock.Mock(status_code=400), body=None)

        async def fake(**kw):
            enviados.append(dict(kw))
            if "reasoning_effort" not in kw:
                raise _recusa()
            return ok

        ferramentas = [{"name": "run_query", "description": "d", "input_schema": {"type": "object"}}]
        # o .env do desenvolvedor pode ter CHAT_OPENAI_REASONING_EFFORT=none; aqui
        # queremos o caminho em que a recusa da API e quem ensina o cliente
        with mock.patch.object(config, "CHAT_OPENAI_REASONING_EFFORT", ""),                 mock.patch.object(client._client.chat.completions, "create", fake):
            r1 = asyncio.run(client.complete(system=[], tools=ferramentas, messages=[], max_tokens=10))
            r2 = asyncio.run(client.complete(system=[], tools=ferramentas, messages=[], max_tokens=10))
        self.assertEqual(r1.text, "pronto")
        self.assertEqual(len(enviados), 3)                       # recusa + retentativa + 2a chamada direta
        self.assertNotIn("reasoning_effort", enviados[0])
        self.assertEqual(enviados[1]["reasoning_effort"], "none")
        self.assertEqual(enviados[2]["reasoning_effort"], "none")  # aprendeu
        self.assertEqual(r2.text, "pronto")

    def test_reasoning_effort_from_config_is_sent(self):
        try:
            import openai  # noqa: F401
        except ImportError:  # pragma: no cover
            self.skipTest("sem SDK da OpenAI")
        client = llm_client.OpenAILLMClient(api_key="k", model="m")
        seen = {}

        async def fake(**kw):
            seen.update(kw)
            return {"choices": [{"finish_reason": "stop", "message": {"content": "x"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

        with mock.patch.object(config, "CHAT_OPENAI_REASONING_EFFORT", "low"), \
                mock.patch.object(client._client.chat.completions, "create", fake):
            asyncio.run(client.complete(system=[], tools=[], messages=[], max_tokens=10))
        self.assertEqual(seen["reasoning_effort"], "low")

    def test_api_error_becomes_llm_error(self):
        try:
            import openai
        except ImportError:  # pragma: no cover
            self.skipTest("sem SDK da OpenAI")
        client = llm_client.OpenAILLMClient(api_key="k", model="m")

        async def boom(**kw):
            raise openai.APIConnectionError(request=mock.Mock())

        with mock.patch.object(client._client.chat.completions, "create", boom):
            with self.assertRaises(llm_client.LLMError):
                asyncio.run(client.complete(system=[], tools=[], messages=[], max_tokens=10))

    def test_factory_follows_provider(self):
        with mock.patch.object(config, "CHAT_PROVIDER", "openai"), mock.patch.object(config, "CHAT_OPENAI_API_KEY", "k"):
            self.assertIsInstance(llm_client.build_llm_client(), llm_client.OpenAIResponsesLLMClient)
        with mock.patch.object(config, "CHAT_PROVIDER", "openai-chat"), mock.patch.object(config, "CHAT_OPENAI_API_KEY", "k"):
            self.assertIsInstance(llm_client.build_llm_client(), llm_client.OpenAILLMClient)
        with mock.patch.object(config, "CHAT_PROVIDER", "anthropic"), mock.patch.object(config, "CHAT_ANTHROPIC_API_KEY", "k"):
            self.assertIsInstance(llm_client.build_llm_client(), llm_client.AnthropicLLMClient)
        with mock.patch.object(config, "CHAT_PROVIDER", "gemini"):
            with self.assertRaises(llm_client.LLMError):
                llm_client.build_llm_client()

    def test_factory_builds_the_chosen_model(self):
        with mock.patch.object(config, "CHAT_PROVIDER", "openai"), mock.patch.object(config, "CHAT_OPENAI_API_KEY", "k"),                 mock.patch.object(config, "CHAT_ANTHROPIC_API_KEY", "k"):
            c = llm_client.build_llm_client("gpt-5.6-luna")
            self.assertIsInstance(c, llm_client.OpenAIResponsesLLMClient)
            self.assertEqual(c.model, "gpt-5.6-luna")
            c = llm_client.build_llm_client("claude-opus-5")
            self.assertIsInstance(c, llm_client.AnthropicLLMClient)
            self.assertEqual(c.model, "claude-opus-5")


if __name__ == "__main__":
    unittest.main()
