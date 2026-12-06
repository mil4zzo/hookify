# -*- coding: utf-8 -*-
"""Rotas do chat (passo 5) com TestClient, store em memoria e loop falso.

O que se prova: os freios respondem ANTES de qualquer chamada (503/429/409),
o POST grava pergunta + pending e dispara o loop uma vez, o polling devolve o
que o loop gravou, a pending orfa vira failed na leitura, cancelar liga a flag
e cancela a task local, e usuario B nao ve a conversa de A (a conferencia da
rota; a RLS do banco e provada em supabase/tests/150_rls.test.sql).
"""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from _chat_fakes import ACTOR, OWNER, PACK, FakeStore, make_scope
from fastapi.testclient import TestClient

import app.main as main
from app.core import config
from app.core import rate_limit as rl
from app.core.auth import get_current_user
from app.routes import chat as chat_routes
from app.services.chat import scope as scope_mod


class _FakeLLM:
    pass


class _Env:
    """Chat ligado, store em memoria, loop falso que grava um desfecho."""

    def __init__(self, *, user=ACTOR, store=None, loop_result="complete", loop_delay=0.0):
        self.user = user
        self.store = store or FakeStore()
        self.loop_calls = []
        self.loop_result = loop_result
        self.loop_delay = loop_delay
        self.llm_models = []

    async def _fake_run_message(self, job, *, llm, store, sb):
        self.loop_calls.append(job)
        try:
            if self.loop_delay:
                await asyncio.sleep(self.loop_delay)
        except asyncio.CancelledError:
            store.update_message(job.message_id, {"status": "cancelled", "failure_reason": "task_cancelled"})
            store.release_lease(job.user_id, job.message_id)
            raise
        store.update_message(job.message_id, {"status": self.loop_result, "content": "Resposta.", "completed_at": "x"})
        store.release_lease(job.user_id, job.message_id)
        return self.loop_result

    def _fake_get_llm(self, model=None):
        self.llm_models.append(model)
        return _FakeLLM()

    def __enter__(self):
        rl._buckets.clear()   # limiter em memoria: nao acumular entre testes
        main.app.dependency_overrides[get_current_user] = lambda: {"user_id": self.user, "token": "t"}
        self._p = [
            mock.patch.object(config, "CHAT_ENABLED", True),
            mock.patch.object(chat_routes, "get_store", lambda: self.store),
            mock.patch.object(chat_routes, "get_llm", self._fake_get_llm),
            mock.patch.object(chat_routes, "get_supabase_service", lambda: object()),
            mock.patch.object(chat_routes, "run_message", self._fake_run_message),
            mock.patch.object(scope_mod, "find_pack_conflicts", lambda sb, a, ids: []),
            mock.patch.object(scope_mod, "open_scope", lambda sb, a, ids, e, ttl: make_scope()),
            mock.patch.object(scope_mod, "close_scope", lambda sb, tok: None),
        ]
        for p in self._p:
            p.start()
        self.client = TestClient(main.app)
        self.client.__enter__()
        return self

    def __exit__(self, *a):
        self.client.__exit__(*a)
        for p in self._p:
            p.stop()
        main.app.dependency_overrides.pop(get_current_user, None)
        chat_routes._tasks.clear()


CREATE = {"pack_ids": [PACK], "action_type": "Purchase", "focus_date_start": "2026-08-01", "focus_date_stop": "2026-08-31"}


def _conv(env) -> str:
    r = env.client.post("/chat/conversations", json=CREATE)
    assert r.status_code == 201, r.text
    return r.json()["conversation"]["id"]


class TestKillSwitch(unittest.TestCase):
    def test_disabled_503_everywhere_and_status_says_so(self):
        with _Env() as env, mock.patch.object(config, "CHAT_ENABLED", False):
            self.assertEqual(env.client.get("/chat/status").json(),
                              {"enabled": False, "quota": None, "busy": None,
                               "max_packs": chat_routes.MAX_PACKS_PER_CONVERSATION,
                               "models": [{"id": m, "label": config.CHAT_MODEL_CATALOG[m]["label"]}
                                          for m in config.CHAT_MODELS],
                               "default_model": config.CHAT_DEFAULT_MODEL})
            for method, path in (("get", "/chat/conversations"), ("post", "/chat/conversations"),
                                 ("post", "/chat/conversations/c1/messages")):
                body = CREATE if path == "/chat/conversations" else {"text": "oi"}
                r = env.client.post(path, json=body) if method == "post" else env.client.get(path)
                self.assertEqual(r.status_code, 503, path)
                self.assertEqual(r.json()["detail"]["code"], "chat_disabled")
            self.assertEqual(env.store.calls, [])   # nada tocou o banco


class TestConversations(unittest.TestCase):
    def test_create_list_get(self):
        with _Env() as env:
            r = env.client.post("/chat/conversations", json=CREATE)
            self.assertEqual(r.status_code, 201)
            body = r.json()
            self.assertEqual(body["packs"][0]["name"], "Meu pack")
            self.assertEqual(body["conversation"]["pack_ids"], [PACK])
            self.assertEqual(body["conversation"]["action_type"], "Purchase")
            self.assertEqual(body["conversation"]["status"], "active")
            cid = body["conversation"]["id"]
            self.assertEqual(env.client.get("/chat/conversations").json()["conversations"][0]["id"], cid)
            self.assertEqual(env.client.get(f"/chat/conversations/{cid}").json()["conversation"]["id"], cid)
            inserted = [c for c in env.store.calls if c[0] == "insert_conversation"][0][1]
            self.assertEqual(inserted["user_id"], ACTOR)

    def test_create_rejects_conflict_missing_pack_and_bad_period(self):
        with _Env() as env:
            with mock.patch.object(scope_mod, "find_pack_conflicts", lambda sb, a, ids: [(PACK, "p2")]):
                r = env.client.post("/chat/conversations", json={**CREATE, "pack_ids": [PACK, "p2"]})
            self.assertEqual(r.status_code, 409)
            self.assertEqual(r.json()["detail"]["code"], "chat_pack_conflict")
            self.assertEqual(r.json()["detail"]["pairs"], [[PACK, "p2"]])
            with mock.patch.object(scope_mod, "open_scope", lambda sb, a, ids, e, ttl: make_scope(empty=True)):
                r = env.client.post("/chat/conversations", json=CREATE)
            self.assertEqual(r.status_code, 404)
            self.assertEqual(r.json()["detail"]["code"], "chat_pack_unavailable")
            r = env.client.post("/chat/conversations", json={**CREATE, "focus_date_stop": "2026-07-01"})
            self.assertEqual(r.status_code, 422)
            self.assertEqual(r.json()["detail"]["code"], "chat_bad_period")
            self.assertEqual(env.client.post("/chat/conversations", json={**CREATE, "pack_ids": []}).status_code, 422)
            # Mensagem LEGIVEL (nao o erro generico do Pydantic) quando passa do teto —
            # 42 packs no topbar derrubou isso em 22/09 com "Nao consegui enviar agora".
            # Teto religado por env (CHAT_MAX_PACKS=10): o padrão (200) coincide com o teto técnico.
            with mock.patch.object(chat_routes, "MAX_PACKS_PER_CONVERSATION", 10):
                many = [f"p{i}" for i in range(11)]
                r = env.client.post("/chat/conversations", json={**CREATE, "pack_ids": many})
            self.assertEqual(r.status_code, 422)
            self.assertEqual(r.json()["detail"]["code"], "chat_too_many_packs")
            self.assertEqual(r.json()["detail"]["max_packs"], 10)
            self.assertEqual([c for c in env.store.calls if c[0] == "insert_conversation"], [])

    def test_other_user_cannot_read_or_write(self):
        with _Env() as env:
            cid = _conv(env)
        with _Env(user=OWNER, store=env.store) as env_b:
            self.assertEqual(env_b.client.get(f"/chat/conversations/{cid}").status_code, 404)
            self.assertEqual(env_b.client.get(f"/chat/conversations/{cid}/messages").status_code, 404)
            self.assertEqual(env_b.client.post(f"/chat/conversations/{cid}/messages", json={"text": "oi"}).status_code, 404)
            self.assertEqual(env_b.client.get("/chat/conversations").json()["conversations"], [])
            self.assertEqual(env_b.loop_calls, [])

    def test_patch_event_writes_system_line(self):
        with _Env() as env:
            cid = _conv(env)
            r = env.client.patch(f"/chat/conversations/{cid}", json={"action_type": "conversion:Lead"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["conversation"]["action_type"], "conversion:Lead")
            sys_rows = [m for m in env.store.messages.values() if m["role"] == "system"]
            self.assertEqual(len(sys_rows), 1)
            self.assertIn("Lead", sys_rows[0]["content"])
            # mesmo evento de novo: nada gravado
            env.client.patch(f"/chat/conversations/{cid}", json={"action_type": "conversion:Lead"})
            self.assertEqual(len([m for m in env.store.messages.values() if m["role"] == "system"]), 1)

    def test_rename_keeps_the_event_and_writes_no_system_line(self):
        """Campo AUSENTE nao e campo nulo: renomear manda so `title`, e action_type=None
        no modelo nao pode ser lido como 'tirar o evento'."""
        with _Env() as env:
            cid = _conv(env)
            env.client.patch(f"/chat/conversations/{cid}", json={"action_type": "conversion:Lead"})
            r = env.client.patch(f"/chat/conversations/{cid}", json={"title": "  Hooks da pre-matricula  "})
            self.assertEqual(r.status_code, 200)
            body = r.json()["conversation"]
            self.assertEqual(body["title"], "Hooks da pre-matricula")   # sem espacos nas pontas
            self.assertEqual(body["action_type"], "conversion:Lead")    # o evento ficou
            self.assertEqual(len([m for m in env.store.messages.values() if m["role"] == "system"]), 1)

    def test_rename_rejects_empty_and_too_long(self):
        with _Env() as env:
            cid = _conv(env)
            r = env.client.patch(f"/chat/conversations/{cid}", json={"title": "   "})
            self.assertEqual(r.status_code, 422)
            self.assertEqual(r.json()["detail"]["code"], "chat_bad_title")
            longo = env.client.patch(f"/chat/conversations/{cid}", json={"title": "x" * (chat_routes.MAX_TITLE_CHARS + 1)})
            self.assertEqual(longo.status_code, 422)

    def test_event_change_does_not_wipe_a_manual_title(self):
        with _Env() as env:
            cid = _conv(env)
            env.client.patch(f"/chat/conversations/{cid}", json={"title": "Meu titulo"})
            r = env.client.patch(f"/chat/conversations/{cid}", json={"action_type": "conversion:Purchase"})
            self.assertEqual(r.json()["conversation"]["title"], "Meu titulo")


class TestSendMessage(unittest.TestCase):
    def test_202_then_polling_reaches_complete(self):
        with _Env() as env:
            cid = _conv(env)
            r = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "  Qual o CPR?  "})
            self.assertEqual(r.status_code, 202, r.text)
            body = r.json()
            self.assertEqual(body["user_message"]["content"], "Qual o CPR?")
            self.assertEqual(body["user_message"]["status"], "complete")
            self.assertEqual(body["assistant_message"]["status"], "pending")
            self.assertEqual(body["quota"]["used"], 1)
            mid = body["assistant_message"]["id"]
            # o loop foi chamado UMA vez, com o job certo
            self.assertEqual(len(env.loop_calls), 1)
            job = env.loop_calls[0]
            self.assertEqual((job.conversation_id, job.message_id, job.user_text), (cid, mid, "Qual o CPR?"))
            self.assertEqual(job.pack_ids, [PACK])
            self.assertTrue(job.needs_title)
            self.assertEqual(job.focus_start.isoformat(), "2026-08-01")
            # sem escolha na tela: o modelo padrao, no cliente E no job (o custo sai dele)
            self.assertEqual(job.model, config.CHAT_DEFAULT_MODEL)
            self.assertEqual(env.llm_models, [config.CHAT_DEFAULT_MODEL])
            # ordem: claim ANTES de gravar; flag de cancel zerada
            names = env.store.names()
            self.assertLess(names.index("claim_lease"), names.index("insert_message"))
            self.assertIn(("update_conversation", cid, {"cancel_requested_at": None}), env.store.calls)
            # polling
            r = env.client.get(f"/chat/conversations/{cid}/messages/{mid}")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["message"]["status"], "complete")
            self.assertEqual(r.json()["message"]["content"], "Resposta.")
            hist = env.client.get(f"/chat/conversations/{cid}/messages").json()
            self.assertEqual([m["role"] for m in hist["messages"]], ["user", "assistant"])
            self.assertIsNone(env.store.lease)

    def test_quota_429_before_anything(self):
        with _Env(store=FakeStore(quota_used=40)) as env, mock.patch.object(config, "CHAT_DAILY_MESSAGE_QUOTA", 40):
            cid = _conv(env)
            r = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "oi"})
            self.assertEqual(r.status_code, 429)
            self.assertEqual(r.json()["detail"]["code"], "chat_quota")
            self.assertIn("resets_at", r.json()["detail"])
            self.assertEqual(env.loop_calls, [])
            self.assertNotIn("claim_lease", env.store.names())
            self.assertNotIn("insert_message", env.store.names())

    def test_lease_busy_409_points_to_running_conversation(self):
        with _Env(loop_delay=5.0) as env:
            cid = _conv(env)
            r1 = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "primeira"})
            self.assertEqual(r1.status_code, 202)
            mid = r1.json()["assistant_message"]["id"]
            cid2 = _conv(env)
            r2 = env.client.post(f"/chat/conversations/{cid2}/messages", json={"text": "segunda"})
            self.assertEqual(r2.status_code, 409)
            d = r2.json()["detail"]
            self.assertEqual((d["code"], d["message_id"], d["conversation_id"]), ("chat_busy", mid, cid))
            self.assertEqual(len(env.loop_calls), 1)
            self.assertEqual(len([m for m in env.store.messages.values() if m["role"] == "user"]), 1)
            # /status mostra a ocupacao
            st = env.client.get("/chat/status").json()
            self.assertEqual(st["busy"]["message_id"], mid)
            self.assertEqual(st["quota"]["quota"], config.CHAT_DAILY_MESSAGE_QUOTA)

    def test_pack_unavailable_conversation_refuses_messages(self):
        with _Env() as env:
            cid = _conv(env)
            env.store.conversations[cid]["status"] = "pack_unavailable"
            r = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "oi"})
            self.assertEqual(r.status_code, 409)
            self.assertEqual(r.json()["detail"]["code"], "chat_pack_unavailable")
            self.assertEqual(env.loop_calls, [])

    def test_no_llm_client_is_503_and_nothing_written(self):
        with _Env() as env, mock.patch.object(chat_routes, "get_llm", mock.Mock(side_effect=RuntimeError("sem chave"))):
            cid = _conv(env)
            r = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "oi"})
            self.assertEqual(r.status_code, 503)
            self.assertNotIn("claim_lease", env.store.names())

    def test_insert_failure_releases_lease(self):
        with _Env() as env:
            cid = _conv(env)
            with mock.patch.object(env.store, "insert_message", side_effect=RuntimeError("rede")):
                r = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "oi"})
            self.assertEqual(r.status_code, 503)
            self.assertIsNone(env.store.lease)
            self.assertEqual(env.loop_calls, [])

    def test_empty_text_422(self):
        with _Env() as env:
            cid = _conv(env)
            self.assertEqual(env.client.post(f"/chat/conversations/{cid}/messages", json={"text": ""}).status_code, 422)


class TestOrphans(unittest.TestCase):
    def test_pending_without_live_lease_becomes_failed_on_read(self):
        with _Env() as env:
            cid = _conv(env)
            env.store.insert_message({"id": "m-orfa", "conversation_id": cid, "user_id": ACTOR, "role": "assistant",
                                      "status": "pending", "content": None})
            env.store.lease = None
            r = env.client.get(f"/chat/conversations/{cid}/messages/m-orfa")
            self.assertEqual(r.json()["message"]["status"], "failed")
            self.assertEqual(r.json()["message"]["failure_reason"], "orphan")
            self.assertEqual(env.store.messages["m-orfa"]["status"], "failed")   # write-through

    def test_pending_with_live_lease_stays_pending_and_expired_lease_fails(self):
        now = datetime.now(timezone.utc)
        live = {"message_id": "m1", "busy_until": (now + timedelta(seconds=60)).isoformat()}
        dead = {"message_id": "m1", "busy_until": (now - timedelta(seconds=1)).isoformat()}
        other = {"message_id": "m2", "busy_until": (now + timedelta(seconds=60)).isoformat()}
        msg = {"id": "m1", "role": "assistant", "status": "pending"}
        self.assertFalse(chat_routes.is_orphan(msg, live))
        self.assertTrue(chat_routes.is_orphan(msg, dead))
        self.assertTrue(chat_routes.is_orphan(msg, other))
        self.assertTrue(chat_routes.is_orphan(msg, None))
        self.assertFalse(chat_routes.is_orphan({**msg, "status": "complete"}, None))
        self.assertFalse(chat_routes.is_orphan({**msg, "role": "user"}, None))

    def test_history_read_does_not_touch_lease_when_nothing_pending(self):
        with _Env() as env:
            cid = _conv(env)
            env.client.get(f"/chat/conversations/{cid}/messages")
            self.assertNotIn("get_lease", env.store.names())


class TestCancel(unittest.TestCase):
    def test_cancel_sets_flag_and_cancels_local_task(self):
        with _Env(loop_delay=5.0) as env:
            cid = _conv(env)
            mid = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "oi"}).json()["assistant_message"]["id"]
            self.assertIn(mid, chat_routes._tasks)
            r = env.client.post(f"/chat/conversations/{cid}/messages/{mid}/cancel")
            self.assertEqual(r.status_code, 202)
            self.assertTrue(r.json()["cancelling"])
            self.assertIsNotNone(env.store.conversations[cid]["cancel_requested_at"])
            # a task local foi cancelada e o (falso) cleanup gravou
            for _ in range(50):
                if env.store.messages[mid]["status"] == "cancelled":
                    break
                env.client.get("/chat/status")   # da tempo ao loop do TestClient
            self.assertEqual(env.store.messages[mid]["status"], "cancelled")
            self.assertIsNone(env.store.lease)
            self.assertNotIn(mid, chat_routes._tasks)

    def test_cancel_of_finished_message_is_noop(self):
        with _Env() as env:
            cid = _conv(env)
            mid = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "oi"}).json()["assistant_message"]["id"]
            r = env.client.post(f"/chat/conversations/{cid}/messages/{mid}/cancel")
            self.assertEqual(r.status_code, 200)
            self.assertFalse(r.json()["cancelling"])
            self.assertIsNone(env.store.conversations[cid]["cancel_requested_at"])

    def test_cancel_unknown_message_404(self):
        with _Env() as env:
            cid = _conv(env)
            self.assertEqual(env.client.post(f"/chat/conversations/{cid}/messages/nao/cancel").status_code, 404)


if __name__ == "__main__":
    unittest.main()


class TestModelChoice(unittest.TestCase):
    """O seletor do drawer: modelo escolhido chega ao cliente e ao job; fora da lista, 422."""

    LISTA = ["gpt-5.6-terra", "gpt-5.6-luna"]

    def test_chosen_model_reaches_client_and_job(self):
        with _Env() as env, mock.patch.object(config, "CHAT_MODELS", self.LISTA),                 mock.patch.object(config, "CHAT_DEFAULT_MODEL", "gpt-5.6-terra"):
            cid = _conv(env)
            r = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "oi", "model": "gpt-5.6-luna"})
            self.assertEqual(r.status_code, 202, r.text)
            self.assertEqual(env.loop_calls[0].model, "gpt-5.6-luna")
            self.assertEqual(env.llm_models, ["gpt-5.6-luna"])
            st = env.client.get("/chat/status").json()
            self.assertEqual([m["id"] for m in st["models"]], self.LISTA)
            self.assertEqual(st["default_model"], "gpt-5.6-terra")

    def test_model_outside_list_is_refused_before_anything(self):
        with _Env() as env, mock.patch.object(config, "CHAT_MODELS", self.LISTA):
            cid = _conv(env)
            before = list(env.store.calls)
            r = env.client.post(f"/chat/conversations/{cid}/messages", json={"text": "oi", "model": "claude-opus-5"})
            self.assertEqual(r.status_code, 422)
            self.assertEqual(r.json()["detail"]["code"], "chat_bad_model")
            self.assertEqual(env.store.calls, before)   # nem cota, nem lease, nem gravacao
            self.assertEqual(env.loop_calls, [])


class TestFeedback(unittest.TestCase):
    """👍/👎 + comentario numa resposta. So o dono, so resposta que terminou."""

    def _answer(self, env, cid, status="complete", role="assistant", mid="m-resp"):
        env.store.insert_message({"id": mid, "conversation_id": cid, "user_id": ACTOR, "role": role,
                                  "status": status, "content": "resposta"})
        return mid

    def _url(self, cid, mid):
        return f"/chat/conversations/{cid}/messages/{mid}/feedback"

    def test_thumbs_down_with_comment_then_clear(self):
        with _Env() as env:
            cid = _conv(env)
            mid = self._answer(env, cid)
            r = env.client.put(self._url(cid, mid), json={"rating": -1, "text": "  faltou o CPR por conjunto  "})
            self.assertEqual(r.status_code, 200)
            body = r.json()["message"]
            self.assertEqual((body["feedback_rating"], body["feedback_text"]), (-1, "faltou o CPR por conjunto"))
            self.assertIsNotNone(env.store.messages[mid]["feedback_at"])
            # limpar: nota e texto vazios apagam tambem a data (o relatorio le por ela)
            r = env.client.put(self._url(cid, mid), json={"rating": None, "text": "   "})
            self.assertEqual(r.json()["message"]["feedback_rating"], None)
            self.assertEqual((env.store.messages[mid]["feedback_text"], env.store.messages[mid]["feedback_at"]), (None, None))

    def test_only_finished_answers_can_be_rated(self):
        with _Env() as env:
            cid = _conv(env)
            for status, role, esperado in (("pending", "assistant", 409), ("cancelled", "assistant", 409),
                                           ("complete", "user", 409), ("partial", "assistant", 200),
                                           ("failed", "assistant", 200)):
                mid = self._answer(env, cid, status=status, role=role, mid=f"m-{status}-{role}")
                r = env.client.put(self._url(cid, mid), json={"rating": 1})
                self.assertEqual(r.status_code, esperado, (status, role))

    def test_bad_input_has_a_readable_code(self):
        with _Env() as env:
            cid = _conv(env)
            mid = self._answer(env, cid)
            r = env.client.put(self._url(cid, mid), json={"rating": 5})
            self.assertEqual((r.status_code, r.json()["detail"]["code"]), (422, "chat_bad_feedback"))
            r = env.client.put(self._url(cid, mid), json={"rating": -1, "text": "x" * (chat_routes.MAX_FEEDBACK_CHARS + 1)})
            self.assertEqual((r.status_code, r.json()["detail"]["code"]), (422, "chat_bad_feedback"))
            self.assertEqual(env.client.put(self._url(cid, "nao-existe"), json={"rating": 1}).status_code, 404)

    def test_other_user_cannot_rate(self):
        with _Env() as env:
            cid = _conv(env)
            mid = self._answer(env, cid)
        with _Env(user=OWNER, store=env.store) as env_b:
            self.assertEqual(env_b.client.put(self._url(cid, mid), json={"rating": -1}).status_code, 404)
        self.assertNotIn("feedback_rating", env.store.messages[mid])
