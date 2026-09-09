# -*- coding: utf-8 -*-
"""As tres ferramentas do chat: validacao de entrada, SQL que vai ao sandbox,
moldura de dado, e o cliente de LLM (traducao da resposta + custo)."""
import asyncio
import unittest
from unittest import mock

from _chat_fakes import OWNER, TOKEN, FakeSb, make_scope

from app.core import config
from app.services.chat import llm_client, sandbox, tools
from app.services.chat.sandbox import QueryResult


class TestAdIds(unittest.TestCase):
    def test_only_digits_dedup_and_cap(self):
        ids, bad, dropped = tools._clean_ad_ids(["1", "1", " 2 ", "3' or 1=1", "", None, "x"], 2)
        self.assertEqual(ids, ["1", "2"])
        self.assertEqual(bad, ["3' or 1=1", "x"])
        self.assertEqual(dropped, 0)
        ids, _, dropped = tools._clean_ad_ids([str(i) for i in range(30)], 20)
        self.assertEqual((len(ids), dropped), (20, 10))

    def test_scalar_input_tolerated(self):
        self.assertEqual(tools._clean_ad_ids("123", 5)[0], ["123"])


class _Sandbox:
    def __init__(self, result):
        self.result = result
        self.sqls = []

    async def __call__(self, sql, token):
        self.sqls.append(sql)
        assert token == TOKEN
        return self.result


def run(coro):
    return asyncio.run(coro)


class TestGetCreatives(unittest.TestCase):
    def test_sql_in_list_missing_and_frame(self):
        sbx = _Sandbox(QueryResult([{"ad_id": "1", "anuncio": "A", "copy": "Compre já"}], None, 5))
        with mock.patch.object(sandbox, "run_query", sbx):
            out = run(tools.execute_tool("get_creatives", {"ad_ids": ["1", "2", "9' --"]}, make_scope(), None))
        self.assertTrue(out.ok)
        self.assertIn("where ad_id in ('1', '2')", sbx.sqls[0])
        self.assertNotIn("9", sbx.sqls[0].split("in (")[1])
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

    def test_unknown_tool_and_internal_error_never_raise(self):
        out = run(tools.execute_tool("drop_everything", {}, make_scope(), None))
        self.assertFalse(out.ok)

        async def boom(sql, token):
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


if __name__ == "__main__":
    unittest.main()
