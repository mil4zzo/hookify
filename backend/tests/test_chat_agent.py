# -*- coding: utf-8 -*-
"""O loop do agente (passo 4) com cliente falso da Anthropic — sem rede, sem banco.

Cada teste e um dos tetos/freios do design 6.4 e prova o DESFECHO GRAVADO
(status, motivo, progresso, uso, lease solto, escopo fechado), nao o caminho.
"""
import asyncio
import unittest
from datetime import date
from unittest import mock

from _chat_fakes import ACTOR, CONV, MSG, PACK, TOKEN, FakeLLM, FakeStore, make_scope, reply_text, reply_tool

from app.core import config
from app.services.chat import agent_loop, sandbox, scope as scope_mod
from app.services.chat.agent_loop import (
    MessageJob,
    clean_title,
    extract_title,
    history_messages,
    rows_before_current,
    run_message,
    title_for,
)
from app.services.chat import llm_client
from app.services.chat.llm_client import LLMError, LLMUsage
from app.services.chat.sandbox import QueryResult


def job(**kw) -> MessageJob:
    base = dict(user_id=ACTOR, conversation_id=CONV, message_id=MSG, user_text="Qual o CPR de agosto?",
                pack_ids=[PACK], action_type="Purchase", focus_start=date(2026, 8, 1), focus_stop=date(2026, 8, 31))
    base.update(kw)
    return MessageJob(**base)


class _Harness:
    """open/close_scope e sandbox.run_query trocados; tudo o resto e real."""

    def __init__(self, *, scope=None, query_result=None, title_model=""):
        self.title_model = title_model
        self.scope = scope or make_scope()
        self.closed: list = []
        self.queries: list[str] = []
        self.query_result = query_result or QueryResult([{"cpr": 12.5}], None, 8)

    def __enter__(self):
        self._p = [
            mock.patch.object(scope_mod, "open_scope", lambda sb, a, p, e, ttl: self.scope),
            mock.patch.object(scope_mod, "close_scope", lambda sb, tok: self.closed.append(tok)),
            mock.patch.object(sandbox, "run_query", self._rq),
            # titulo pelo modelo DESLIGADO por padrao: ligado, `title_for` construiria o
            # cliente de verdade e a suite gastaria chamada na OpenAI (a chave esta no
            # .env). Quem testa esse caminho liga e troca o cliente (TestTitleByModel).
            mock.patch.object(config, "CHAT_TITLE_MODEL", self.title_model),
        ]
        for p in self._p:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self._p:
            p.stop()

    async def _rq(self, sql, token, params=None):
        self.queries.append(sql)
        assert token == TOKEN
        r = self.query_result
        return r(sql) if callable(r) else r


def run(job_, llm, store, sb=None, **kw):
    return asyncio.run(run_message(job_, llm=llm, store=store, sb=sb or object(), **kw))


class TestHappyPath(unittest.TestCase):
    def test_query_then_answer_is_complete_with_progress_usage_and_cleanup(self):
        llm = FakeLLM([
            reply_tool("run_query", {"sql": "select sum(spend) as s from ad_daily", "purpose": "gasto total"},
                       usage=LLMUsage(12_000, 80, cache_read_input_tokens=10_000)),
            reply_text("O CPR de agosto foi **R$ 12,50**.", usage=LLMUsage(13_000, 200, cache_read_input_tokens=12_000)),
        ])
        store = FakeStore()
        store.lease = {"user_id": ACTOR, "message_id": MSG}
        with _Harness() as h:
            status = run(job(needs_title=True), llm, store)
        self.assertEqual(status, "complete")
        final = store.messages[MSG]
        self.assertEqual(final["status"], "complete")
        self.assertIsNone(final["failure_reason"])
        self.assertIn("12,50", final["content"])
        self.assertIsNotNone(final["completed_at"])
        # progresso gravado a cada volta (antes do fim) e no fim
        progress_updates = [c for c in store.calls if c[0] == "update_message" and "progress" in c[2] and "status" not in c[2]]
        self.assertEqual(len(progress_updates), 1)
        self.assertEqual(progress_updates[0][2]["progress"][0]["purpose"], "gasto total")
        self.assertEqual(progress_updates[0][2]["progress"][0]["rows"], 1)
        # tool_calls sem resultado bruto
        self.assertEqual(final["tool_calls"][0]["input"]["sql"], "select sum(spend) as s from ad_daily")
        self.assertNotIn("rows_data", str(final["tool_calls"]))
        self.assertEqual(final["tool_calls"][0]["output_summary"], "1 linha(s)")
        # uso com custo
        u = final["usage"]
        self.assertEqual(u["input_tokens"], 25_000)
        self.assertEqual(u["cache_read_input_tokens"], 22_000)
        self.assertEqual(u["calls"], 2)
        self.assertGreater(u["cost_usd"], 0)
        self.assertEqual(u["model"], llm_client.active_model_name())
        # cleanup: lease solto e escopo fechado
        self.assertIsNone(store.lease)
        self.assertEqual(h.closed, [TOKEN])
        # titulo da 1a resposta
        self.assertEqual(store.conversation["title"], "O CPR de agosto foi R$ 12,50.")
        # segunda chamada: tool_result do 1o turno com cache_control, e so ele
        msgs = llm.calls[1]["messages"]
        marked = [b for m in msgs for b in m["content"] if b.get("cache_control")]
        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0]["type"], "tool_result")
        self.assertIn('"cpr": 12.5', marked[0]["content"])
        # sem tool_choice fora da volta forcada
        self.assertIsNone(llm.calls[0]["tool_choice"])
        self.assertIsNone(llm.calls[1]["tool_choice"])

    def test_cache_breakpoint_moves_to_the_latest_tool_result(self):
        llm = FakeLLM([
            reply_tool("run_query", {"sql": "select 1", "purpose": "a"}),
            reply_tool("run_query", {"sql": "select 2", "purpose": "b"}),
            reply_text("fim"),
        ])
        store = FakeStore()
        with _Harness():
            run(job(), llm, store)
        msgs = llm.calls[2]["messages"]
        marked = [(i, b) for i, m in enumerate(msgs) for b in m["content"] if b.get("cache_control")]
        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0][0], len(msgs) - 1)   # o ultimo turno

    def test_cada_widget_da_mensagem_ganha_um_id_que_o_modelo_cita(self):
        ask = {"inicio": "2026-08-01", "fim": "2026-08-31"}
        llm = FakeLLM([reply_tool("list_ads", ask), reply_tool("run_query", {"sql": "select 1", "purpose": "x"}),
                       reply_tool("list_ads", ask), reply_text("{{lista-1}}\n\n{{lista-2}}")])
        store = FakeStore()
        rows = QueryResult([{"nome": "A", "spend": 1.0, "_total": 1, "_pos": 1}], None, 1)
        with _Harness(query_result=rows):
            run(job(), llm, store)
        calls = store.messages[MSG]["tool_calls"]
        self.assertEqual([c.get("widget", {}).get("id") for c in calls], ["lista-1", None, "lista-2"])
        self.assertIn('"widget": "lista-2"', llm.calls[3]["messages"][-1]["content"][0]["content"])

    def test_no_title_when_conversation_already_has_one(self):
        llm = FakeLLM([reply_text("Resposta direta sem consulta.")])
        store = FakeStore()
        with _Harness():
            run(job(needs_title=False), llm, store)
        self.assertNotIn("set_title", store.names())


class TestCaps(unittest.TestCase):
    def test_max_turns_forces_final_answer_and_partial(self):
        llm = FakeLLM([reply_tool("run_query", {"sql": "select 1", "purpose": "x"}, text="olhando")] * 14
                      + [reply_text("Parcial: o que apurei foi ...")])
        store = FakeStore()
        with _Harness():
            status = run(job(), llm, store)
        self.assertEqual(status, "partial")
        self.assertEqual(store.messages[MSG]["failure_reason"], "max_turns")
        self.assertEqual(len(llm.calls), config.CHAT_MAX_TURNS)
        last = llm.calls[-1]
        self.assertEqual(last["tool_choice"], {"type": "none"})
        self.assertIn("Responda AGORA", last["messages"][-1]["content"][-1]["text"])
        self.assertIsNone(llm.calls[-2]["tool_choice"])
        self.assertIn("Parcial", store.messages[MSG]["content"])
        self.assertEqual(len(store.messages[MSG]["progress"]), 14)

    def test_input_budget_partial_when_text_exists(self):
        llm = FakeLLM([reply_tool("run_query", {"sql": "select 1", "purpose": "x"}, text="Ja vi que o gasto subiu.",
                                  usage=LLMUsage(500_000, 10))])
        store = FakeStore()
        with _Harness():
            status = run(job(), llm, store)
        self.assertEqual(status, "partial")
        self.assertEqual(store.messages[MSG]["failure_reason"], "input_budget")
        self.assertEqual(store.messages[MSG]["content"], "Ja vi que o gasto subiu.")
        self.assertEqual(len(llm.calls), 1)   # nao gasta outra chamada

    def test_input_budget_failed_when_no_text(self):
        llm = FakeLLM([reply_tool("run_query", {"sql": "select 1", "purpose": "x"}, usage=LLMUsage(500_000, 10))])
        store = FakeStore()
        with _Harness():
            status = run(job(), llm, store)
        self.assertEqual(status, "failed")
        self.assertEqual(store.messages[MSG]["failure_reason"], "input_budget")

    def test_three_consecutive_tool_failures_force_final_partial(self):
        llm = FakeLLM([reply_tool("run_query", {"sql": "selec 1", "purpose": "x"})] * 3
                      + [reply_text("Tentei 3 consultas e falharam por sintaxe.")])
        store = FakeStore()
        err = QueryResult([], None, 3, error="syntax error", sqlstate="42601")
        with _Harness(query_result=err):
            status = run(job(), llm, store)
        self.assertEqual(status, "partial")
        self.assertEqual(store.messages[MSG]["failure_reason"], "tool_failures")
        self.assertEqual(len(llm.calls), 4)
        self.assertEqual(llm.calls[3]["tool_choice"], {"type": "none"})
        self.assertIn("3 vezes", llm.calls[3]["messages"][-1]["content"][-1]["text"])
        self.assertTrue(all(p.get("error") for p in store.messages[MSG]["progress"]))
        # tool_result de erro vai com is_error
        tr = llm.calls[1]["messages"][-1]["content"][0]
        self.assertTrue(tr["is_error"])

    def test_failure_counter_resets_on_success(self):
        seq = iter([False, False, True, False, False, True])   # nunca 3 seguidas

        def rq(sql):
            ok = next(seq)
            return QueryResult([{"n": 1}], None, 1) if ok else QueryResult([], None, 1, error="e", sqlstate="42601")

        llm = FakeLLM([reply_tool("run_query", {"sql": "s", "purpose": "x"})] * 6 + [reply_text("ok")])
        store = FakeStore()
        with _Harness(query_result=rq):
            status = run(job(), llm, store)
        self.assertEqual(status, "complete")
        self.assertEqual(len(llm.calls), 7)

    def test_max_tokens_cut_is_partial(self):
        llm = FakeLLM([reply_text("Texto cortado no meio", stop="max_tokens")])
        store = FakeStore()
        with _Harness():
            self.assertEqual(run(job(), llm, store), "partial")
        self.assertEqual(store.messages[MSG]["failure_reason"], "max_tokens")

    def test_timeout_is_failed_and_still_cleans_up(self):
        llm = FakeLLM([reply_text("nunca chega")], delay=1.0)
        store = FakeStore()
        store.lease = {"user_id": ACTOR, "message_id": MSG}
        with _Harness() as h, mock.patch.object(config, "CHAT_MAX_SECONDS", 0.2):
            status = run(job(), llm, store)
        self.assertEqual(status, "failed")
        self.assertEqual(store.messages[MSG]["failure_reason"], "timeout")
        self.assertIsNone(store.lease)
        self.assertEqual(h.closed, [TOKEN])


class TestCancel(unittest.TestCase):
    def test_cancel_requested_between_turns(self):
        llm = FakeLLM([reply_tool("run_query", {"sql": "select 1", "purpose": "x"}, text="vendo")] * 5 + [reply_text("fim")])
        store = FakeStore()
        store.cancel_after_updates = 1      # pedido chega depois do 1o progresso gravado
        with _Harness():
            status = run(job(), llm, store)
        self.assertEqual(status, "cancelled")
        self.assertEqual(store.messages[MSG]["failure_reason"], "user")
        self.assertEqual(len(llm.calls), 1)          # a 2a volta nao acontece
        self.assertEqual(store.messages[MSG]["content"], "vendo")

    def test_task_cancelled_mid_call_runs_shielded_cleanup(self):
        """Dois cancel(): o 1o interrompe a chamada a API; o 2o chega DURANTE o
        cleanup (shutdown insistindo, timeout externo). Sem o shield, o 2o
        cancel corta o cleanup no meio: lease preso e escopo orfao."""
        import time as _t

        async def go():
            block = asyncio.Event()
            llm = FakeLLM([reply_text("x")], block=block)
            store = FakeStore()
            store.lease = {"user_id": ACTOR, "message_id": MSG}
            slow_update = store.update_message

            def _slow(message_id, fields):
                _t.sleep(0.3)                     # o cleanup esta em to_thread quando o 2o cancel chega
                return slow_update(message_id, fields)

            store.update_message = _slow
            with _Harness() as h:
                task = asyncio.create_task(run_message(job(), llm=llm, store=store, sb=object()))
                await asyncio.sleep(0.05)          # esta esperando a API
                task.cancel()
                await asyncio.sleep(0.1)           # ja esta no cleanup (update_message lento)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            return store, h

        store, h = asyncio.run(go())
        self.assertEqual(store.messages[MSG]["status"], "cancelled")
        self.assertEqual(store.messages[MSG]["failure_reason"], "task_cancelled")
        self.assertIsNone(store.lease)
        self.assertEqual(h.closed, [TOKEN])


class TestFailures(unittest.TestCase):
    def test_api_error_is_failed_api(self):
        llm = FakeLLM([], raise_exc=LLMError("529"))
        store = FakeStore()
        with _Harness() as h:
            self.assertEqual(run(job(), llm, store), "failed")
        self.assertEqual(store.messages[MSG]["failure_reason"], "api")
        self.assertEqual(h.closed, [TOKEN])

    def test_internal_exception_is_failed_internal(self):
        llm = FakeLLM([], raise_exc=ValueError("bug"))
        store = FakeStore()
        with _Harness():
            self.assertEqual(run(job(), llm, store), "failed")
        self.assertEqual(store.messages[MSG]["failure_reason"], "internal")

    def test_empty_scope_is_pack_unavailable_without_calling_api(self):
        llm = FakeLLM([reply_text("x")])
        store = FakeStore()
        with _Harness(scope=make_scope(empty=True)) as h:
            self.assertEqual(run(job(), llm, store), "failed")
        self.assertEqual(store.messages[MSG]["failure_reason"], "pack_unavailable")
        self.assertEqual(llm.calls, [])
        self.assertEqual(h.closed, [None])   # close_scope tolera token None

    def test_cleanup_step_failure_does_not_block_the_others(self):
        llm = FakeLLM([reply_text("ok")])
        store = FakeStore()
        store.lease = {"user_id": ACTOR, "message_id": MSG}
        with _Harness() as h, mock.patch.object(store, "update_message", side_effect=RuntimeError("rede")):
            self.assertEqual(run(job(), llm, store), "complete")
        self.assertIsNone(store.lease)
        self.assertEqual(h.closed, [TOKEN])


class TestHistory(unittest.TestCase):
    ROWS = [
        {"id": "u1", "role": "user", "content": "Qual o gasto?", "status": "complete", "tool_calls": []},
        {"id": "a1", "role": "assistant", "content": "R$ 100.", "status": "complete",
         "tool_calls": [{"tool": "run_query", "input": {"sql": "select sum(spend) from ad_daily", "purpose": "g"},
                         "output_summary": "1 linha(s)", "rows": 1}]},
        {"id": "u2", "role": "user", "content": "E o CPR?", "status": "complete", "tool_calls": []},
        {"id": "a2", "role": "assistant", "content": None, "status": "failed", "tool_calls": []},
        {"id": "s1", "role": "system", "content": "Evento agora: Compra", "status": "complete", "tool_calls": []},
        {"id": "u3", "role": "user", "content": "Qual o CPR de agosto?", "status": "complete", "tool_calls": []},
        {"id": MSG, "role": "assistant", "content": None, "status": "pending", "tool_calls": []},
    ]

    def test_history_is_text_only_with_queries_and_without_failed_rows(self):
        msgs = history_messages(self.ROWS, 100_000)
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "user"])
        self.assertIn("```sql\nselect sum(spend) from ad_daily\n```", msgs[1]["content"][0]["text"])
        self.assertNotIn("1 linha", msgs[1]["content"][0]["text"])          # sem resultado
        self.assertIn("Nota do sistema: Evento agora: Compra", msgs[2]["content"][0]["text"])
        self.assertIn("E o CPR?", msgs[2]["content"][0]["text"])            # fundido
        self.assertTrue(all(b["type"] == "text" for m in msgs for b in m["content"]))

    def test_history_trims_oldest_and_starts_with_user(self):
        rows = [{"id": f"u{i}", "role": "user", "content": "p" * 1000, "status": "complete", "tool_calls": []}
                if i % 2 == 0 else
                {"id": f"a{i}", "role": "assistant", "content": "r" * 1000, "status": "complete", "tool_calls": []}
                for i in range(20)]
        msgs = history_messages(rows, 3500)
        self.assertEqual(msgs[0]["role"], "user")
        self.assertLessEqual(sum(len(b["text"]) for m in msgs for b in m["content"]), 3500)
        self.assertEqual(msgs[-1]["role"], "assistant")

    def test_rows_before_current_cuts_at_pending_and_drops_the_question(self):
        rows = rows_before_current(self.ROWS, MSG, "Qual o CPR de agosto?")
        self.assertEqual([r["id"] for r in rows], ["u1", "a1", "u2", "a2", "s1"])
        # pergunta diferente da gravada (nao deveria acontecer): nada e tirado
        self.assertEqual(rows_before_current(self.ROWS, MSG, "outra")[-1]["id"], "u3")

    def test_loop_sends_history_then_the_question_once(self):
        llm = FakeLLM([reply_text("ok")])
        store = FakeStore(history=self.ROWS)
        with _Harness():
            run(job(), llm, store)
        sent = llm.calls[0]["messages"]
        self.assertEqual(sent[-1]["role"], "user")
        self.assertEqual(sent[-1]["content"][-1]["text"], "Qual o CPR de agosto?")
        self.assertIn("Nota do sistema", sent[-1]["content"][0]["text"])   # nota fica, no mesmo turno
        flat = " ".join(b["text"] for m in sent for b in m["content"])
        self.assertEqual(flat.count("Qual o CPR de agosto?"), 1)
        self.assertEqual(sent[0]["role"], "user")
        self.assertEqual([m["role"] for m in sent], ["user", "assistant", "user"])
        # system: blocos estaticos + setup com o pack por nome, sem ids
        sys_text = " ".join(b["text"] for b in llm.calls[0]["system"])
        self.assertIn("Meu pack", sys_text)
        self.assertNotIn(ACTOR, sys_text)
        self.assertNotIn(PACK, sys_text)
        self.assertEqual([t["name"] for t in llm.calls[0]["tools"]], ["run_query", "get_creatives", "get_transcripts", "get_lead_economics", "list_ads",
                                                                     "show_ads", "show_video", "chart_series", "daily_series",
                                                                     "get_judgment_criteria", "explain_change"])


class TestTitle(unittest.TestCase):
    def test_strips_markdown_and_caps_60(self):
        self.assertEqual(extract_title("## **CPR de agosto**: subiu 12%\n\nmais", "q"), "CPR de agosto: subiu 12%")
        self.assertEqual(len(extract_title("x" * 200, "q")), 60)

    def test_cuts_at_word_boundary(self):
        # o titulo real de 22/09, cortado seco em 60 caracteres, terminava em "Pré-Matr"
        t = extract_title("No período disponível 17–21/09/2026 do pack EI.31 - Pré-Matrícula, os 3 maiores", "q")
        self.assertEqual(t, "No período disponível 17–21/09/2026 do pack EI.31…")

    def test_falls_back_to_question(self):
        self.assertEqual(extract_title("ok", "Qual o gasto de julho?"), "Qual o gasto de julho?")
        self.assertEqual(extract_title("", ""), "Conversa")


ANSWER = "No período disponível 17–21/09/2026 do pack EI.31, os 3 maiores Hooks foram:"


class TestTitleByModel(unittest.TestCase):
    """O titulo vem de um modelo barato; a primeira linha da resposta e o piso."""

    def _run(self, llm, *, model="gpt-5.6-luna"):
        with mock.patch.object(config, "CHAT_TITLE_MODEL", model),              mock.patch.object(agent_loop, "build_llm_client", lambda m: llm):
            return asyncio.run(title_for("qual o top 3 hooks do pack?", ANSWER))

    def test_model_title_wins_and_carries_its_own_price(self):
        llm = FakeLLM([reply_text('"Top 3 hooks — EI.31"', LLMUsage(900, 12))])
        title, usage = self._run(llm)
        self.assertEqual(title, "Top 3 hooks — EI.31")      # aspas fora
        # o modelo do TITULO decide o preco: com o global (Terra, US$2/12) daria ~10x
        self.assertEqual(usage.model, "gpt-5.6-luna")
        self.assertAlmostEqual(usage.cost_usd(), 900 * 0.2e-6 + 12 * 1.2e-6, places=6)
        # so a pergunta + o COMECO da resposta vao no prompt (entrada curta)
        sent = llm.calls[0]["messages"][0]["content"][0]["text"]
        self.assertIn("qual o top 3 hooks do pack?", sent)
        self.assertIn("No período disponível", sent)
        self.assertEqual(llm.calls[0]["tools"], [])

    def test_api_failure_falls_back_to_answer_and_costs_nothing(self):
        llm = FakeLLM([], raise_exc=LLMError("500"))
        title, usage = self._run(llm)
        self.assertEqual(title, extract_title(ANSWER, "q"))
        self.assertIsNone(usage)

    def test_empty_answer_from_model_falls_back(self):
        title, _ = self._run(FakeLLM([reply_text("   ")]))
        self.assertEqual(title, extract_title(ANSWER, "q"))

    def test_disabled_never_calls_the_api(self):
        llm = FakeLLM([reply_text("nao deveria ser chamado")])
        title, usage = self._run(llm, model="")
        self.assertEqual(title, extract_title(ANSWER, "q"))
        self.assertIsNone(usage)
        self.assertEqual(llm.calls, [])

    def test_loop_grava_titulo_do_modelo_e_o_custo_dele_separado(self):
        """No loop inteiro: titulo do modelo barato na conversa, e o custo dele num
        campo PROPRIO do usage — somar no total misturaria preco de modelos diferentes."""
        answer = FakeLLM([reply_text("Resposta.", LLMUsage(1000, 50))])
        titler = FakeLLM([reply_text("Top 3 hooks do EI.31", LLMUsage(800, 10))])
        store = FakeStore()
        with _Harness(title_model="gpt-5.6-luna"),              mock.patch.object(agent_loop, "build_llm_client", lambda m: titler):
            run(job(needs_title=True), answer, store)
        self.assertEqual(store.conversation["title"], "Top 3 hooks do EI.31")
        u = store.messages[MSG]["usage"]
        self.assertEqual(u["model"], llm_client.active_model_name())   # o da RESPOSTA
        self.assertEqual(u["input_tokens"], 1000)                      # sem os 800 do titulo
        self.assertEqual(u["title"]["model"], "gpt-5.6-luna")
        self.assertAlmostEqual(u["title"]["cost_usd"], 800 * 0.2e-6 + 10 * 1.2e-6, places=6)

    def test_clean_title_cuts_and_strips(self):
        self.assertEqual(clean_title("## **Top hooks**\noutra linha"), "Top hooks")
        self.assertEqual(clean_title("Titulo com ponto final."), "Titulo com ponto final")
        self.assertLessEqual(len(clean_title("palavra " * 30)), 60)
        self.assertEqual(clean_title(""), "")


if __name__ == "__main__":
    unittest.main()
