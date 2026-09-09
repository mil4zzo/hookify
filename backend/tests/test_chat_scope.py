# -*- coding: utf-8 -*-
"""Escopo de uma mensagem do chat: o Python so traduz o que o banco decidiu.

`chat_open_scope` (migration 150) resolve acesso, dono, evento, corte de MQL e
cerca no banco e devolve um jsonb. Estes testes protegem a traducao (tipos,
tolerancia a numeric-como-string, token None quando nada e acessivel), o payload
que enviamos a RPC (ator + ids limpos + evento cru + ttl — NUNCA pares nem dono,
que so o banco pode afirmar) e o fechamento tolerante a falha.
"""
import unittest
from datetime import date

from app.services.chat.scope import close_scope, find_pack_conflicts, open_scope, parse_scope


class _Resp:
    def __init__(self, data):
        self.data = data


class _Fluent:
    def __init__(self, resp):
        self._resp = resp

    def __getattr__(self, _name):
        def _chain(*_a, **_k):
            return self
        return _chain

    def execute(self):
        return self._resp


class _FakeSb:
    def __init__(self, rpcs=None):
        self._rpcs = rpcs or {}
        self.calls = []

    def rpc(self, name, params=None):
        self.calls.append((name, params))
        v = self._rpcs.get(name)
        if isinstance(v, Exception):
            raise v
        return _Fluent(_Resp(v))


ACTOR = "aaaaaaaa-0000-4000-8000-000000000001"
OWNER = "bbbbbbbb-0000-4000-8000-000000000002"
P_OWN, P_SHARED, P_GONE = "p-own", "p-shared", "p-gone"

PAYLOAD = {
    "token": "tok-1",
    "packs": [
        {"pack_id": P_OWN, "owner_id": ACTOR, "role": "dono", "name": "Meu pack",
         "date_start": "2026-07-07", "date_stop": "2026-08-17"},
        {"pack_id": P_SHARED, "owner_id": OWNER, "role": "viewer", "name": "Pack do outro",
         "date_start": "2026-08-26", "date_stop": "2026-09-08"},
    ],
    "missing_pack_ids": [P_GONE],
    "action_key": "conversion:Purchase",
    "conv_key_id": 79,
    "mql_cut": "80",            # numeric chega como string pelo PostgREST
    "fence_start": "2026-07-07",
    "fence_stop": "2026-09-08",
}


class TestParse(unittest.TestCase):
    def test_full_payload(self) -> None:
        sc = parse_scope(ACTOR, PAYLOAD)
        self.assertEqual(sc.token, "tok-1")
        self.assertEqual(sc.pairs, [{"pack_id": P_OWN, "owner_id": ACTOR}, {"pack_id": P_SHARED, "owner_id": OWNER}])
        self.assertEqual(sc.owners, [ACTOR, OWNER])
        self.assertEqual([p.role for p in sc.packs], ["dono", "viewer"])
        self.assertEqual(sc.missing_pack_ids, [P_GONE])
        self.assertEqual(sc.action_key, "conversion:Purchase")
        self.assertEqual(sc.conv_key_id, 79)
        self.assertEqual(sc.mql_cut, 80.0)
        self.assertEqual((sc.fence_start, sc.fence_stop), (date(2026, 7, 7), date(2026, 9, 8)))

    def test_nothing_accessible(self) -> None:
        sc = parse_scope(ACTOR, {"token": None, "packs": [], "missing_pack_ids": [P_GONE],
                                 "action_key": None, "conv_key_id": None, "mql_cut": None,
                                 "fence_start": None, "fence_stop": None})
        self.assertIsNone(sc.token)
        self.assertTrue(sc.is_empty)
        self.assertIsNone(sc.fence_start)

    def test_mql_null_stays_none_never_zero(self) -> None:
        sc = parse_scope(ACTOR, {**PAYLOAD, "mql_cut": None})
        self.assertIsNone(sc.mql_cut)

    def test_unknown_event_conv_key_none(self) -> None:
        sc = parse_scope(ACTOR, {**PAYLOAD, "conv_key_id": None, "action_key": "conversion:Inexistente"})
        self.assertIsNone(sc.conv_key_id)
        self.assertEqual(sc.action_key, "conversion:Inexistente")

    def test_garbage_payload_raises(self) -> None:
        with self.assertRaises(RuntimeError):
            parse_scope(ACTOR, "nao e dict")

    def test_pack_rows_missing_fields_are_dropped(self) -> None:
        sc = parse_scope(ACTOR, {**PAYLOAD, "packs": [{"pack_id": P_OWN}]})  # sem owner/datas
        self.assertTrue(sc.is_empty)


class TestOpenScope(unittest.TestCase):
    def test_sends_actor_ids_raw_event_and_ttl_only(self) -> None:
        sb = _FakeSb({"chat_open_scope": PAYLOAD})
        sc = open_scope(sb, ACTOR, [P_OWN, " ", P_GONE, P_OWN, P_SHARED], " Purchase ", 300)
        self.assertEqual(sc.token, "tok-1")
        name, params = sb.calls[0]
        self.assertEqual(name, "chat_open_scope")
        self.assertEqual(params, {
            "p_actor_id": ACTOR,
            "p_pack_ids": [P_OWN, P_GONE, P_SHARED],   # limpos, sem duplicata, na ordem
            "p_action_key": "Purchase",                # cru: a normalizacao e do banco
            "p_ttl_seconds": 300,
        })
        self.assertNotIn("p_pairs", params)             # dono nunca vem do Python

    def test_no_event_sends_null(self) -> None:
        sb = _FakeSb({"chat_open_scope": PAYLOAD})
        open_scope(sb, ACTOR, [P_OWN], "  ", 300)
        self.assertIsNone(sb.calls[0][1]["p_action_key"])

    def test_no_ids_does_not_call_the_database(self) -> None:
        sb = _FakeSb({"chat_open_scope": PAYLOAD})
        sc = open_scope(sb, ACTOR, ["", None], "x", 300)
        self.assertEqual(sb.calls, [])
        self.assertIsNone(sc.token)
        self.assertTrue(sc.is_empty)

    def test_list_wrapped_payload_is_unwrapped(self) -> None:
        sb = _FakeSb({"chat_open_scope": [PAYLOAD]})
        self.assertEqual(open_scope(sb, ACTOR, [P_OWN], None, 300).token, "tok-1")


class TestCloseAndConflicts(unittest.TestCase):
    def test_close_scope_swallows_errors(self) -> None:
        sb = _FakeSb({"chat_close_scope": RuntimeError("rede")})
        close_scope(sb, "tok-1")  # nao levanta: o sweep cobre
        self.assertEqual(sb.calls[0][0], "chat_close_scope")

    def test_close_scope_without_token_is_noop(self) -> None:
        sb = _FakeSb()
        close_scope(sb, None)
        self.assertEqual(sb.calls, [])

    def test_conflicts_single_pack_skips_rpc(self) -> None:
        sb = _FakeSb({"detect_pack_conflicts": [{"pack_a": P_OWN, "pack_b": P_SHARED}]})
        self.assertEqual(find_pack_conflicts(sb, ACTOR, [P_OWN]), [])
        self.assertEqual(sb.calls, [])

    def test_conflicts_pairs(self) -> None:
        sb = _FakeSb({"detect_pack_conflicts": [{"pack_a": P_OWN, "pack_b": P_SHARED}]})
        pairs = find_pack_conflicts(sb, ACTOR, [P_OWN, P_SHARED])
        self.assertEqual(pairs, [(P_OWN, P_SHARED)])
        self.assertEqual(sb.calls[0][1], {"p_pack_ids": [P_OWN, P_SHARED], "p_actor_id": ACTOR})


if __name__ == "__main__":
    unittest.main()
