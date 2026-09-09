# -*- coding: utf-8 -*-
"""Escopo de uma mensagem do chat: acesso, dono, evento, corte de MQL e cerca —
resolvidos com um Supabase falso, sem rede.

O que estes testes protegem: pack compartilhado guarda dado sob o DONO (o par e
(pack, dono), nunca (pack, ator)); pack inacessivel sai do escopo e aparece em
missing_pack_ids; evento sem prefixo vira conversion:*; chave desconhecida vira
conv_key_id None (resultados 0, como na RPC); corte de MQL indefinido e None,
nunca 0; cerca e min/max das datas ATUAIS dos packs acessiveis.
"""
import unittest
from datetime import date

from app.services.chat import scope as scope_mod
from app.services.chat.scope import ChatScope, ScopePack, normalize_action_key, open_scope, resolve_scope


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
    """rpc(name) e table(name) devolvem respostas fixas; guarda o que foi chamado."""

    def __init__(self, rpcs=None, tables=None):
        self._rpcs = rpcs or {}
        self._tables = tables or {}
        self.calls = []

    def rpc(self, name, params=None):
        self.calls.append(("rpc", name, params))
        v = self._rpcs.get(name)
        if isinstance(v, Exception):
            raise v
        return _Fluent(_Resp(v))

    def table(self, name):
        self.calls.append(("table", name))
        return _Fluent(_Resp(self._tables.get(name, [])))


ACTOR = "aaaaaaaa-0000-4000-8000-000000000001"
OWNER = "bbbbbbbb-0000-4000-8000-000000000002"
P_OWN, P_SHARED, P_GONE = "p-own", "p-shared", "p-gone"


def _sb(*, mql=80, conv=[{"id": 79}], access=None, packs=None):
    access = access if access is not None else [
        {"pack_id": P_OWN, "owner_id": ACTOR, "role": "dono"},
        {"pack_id": P_SHARED, "owner_id": OWNER, "role": "viewer"},
    ]
    packs = packs if packs is not None else [
        {"id": P_OWN, "user_id": ACTOR, "name": "Meu pack", "date_start": "2026-07-07", "date_stop": "2026-08-17"},
        {"id": P_SHARED, "user_id": OWNER, "name": "Pack do outro", "date_start": "2026-08-26", "date_stop": "2026-09-08"},
    ]
    return _FakeSb(
        rpcs={"resolve_pack_access": access, "resolve_pack_mql_leadscore_min": mql, "chat_open_scope": "tok-1"},
        tables={"conversion_keys": conv, "packs": packs},
    )


class TestNormalize(unittest.TestCase):
    def test_no_prefix_becomes_conversion(self) -> None:
        self.assertEqual(normalize_action_key("Purchase"), "conversion:Purchase")

    def test_prefixed_kept(self) -> None:
        self.assertEqual(normalize_action_key("action:add_payment_info"), "action:add_payment_info")
        self.assertEqual(normalize_action_key("conversion:Lead"), "conversion:Lead")

    def test_empty_is_none(self) -> None:
        self.assertIsNone(normalize_action_key(""))
        self.assertIsNone(normalize_action_key("   "))
        self.assertIsNone(normalize_action_key(None))


class TestResolveScope(unittest.TestCase):
    def test_pairs_use_owner_not_actor(self) -> None:
        sc = resolve_scope(_sb(), ACTOR, [P_OWN, P_SHARED], "Purchase")
        self.assertEqual(sc.pairs, [{"pack_id": P_OWN, "owner_id": ACTOR}, {"pack_id": P_SHARED, "owner_id": OWNER}])
        self.assertEqual(sc.owners, [ACTOR, OWNER])
        self.assertEqual([p.role for p in sc.packs], ["dono", "viewer"])

    def test_missing_pack_leaves_scope_and_is_reported(self) -> None:
        sc = resolve_scope(_sb(), ACTOR, [P_OWN, P_GONE, P_SHARED], None)
        self.assertEqual(sc.missing_pack_ids, [P_GONE])
        self.assertEqual([p.pack_id for p in sc.packs], [P_OWN, P_SHARED])

    def test_fence_is_min_max_of_accessible_packs(self) -> None:
        sc = resolve_scope(_sb(), ACTOR, [P_OWN, P_SHARED], None)
        self.assertEqual((sc.fence_start, sc.fence_stop), (date(2026, 7, 7), date(2026, 9, 8)))

    def test_event_resolved_and_normalized(self) -> None:
        sb = _sb()
        sc = resolve_scope(sb, ACTOR, [P_OWN], "Purchase")
        self.assertEqual(sc.action_key, "conversion:Purchase")
        self.assertEqual(sc.conv_key_id, 79)

    def test_unknown_event_gives_none_not_error(self) -> None:
        sc = resolve_scope(_sb(conv=[]), ACTOR, [P_OWN], "Inexistente")
        self.assertEqual(sc.action_key, "conversion:Inexistente")
        self.assertIsNone(sc.conv_key_id)

    def test_mql_cut_none_when_rpc_says_null(self) -> None:
        sc = resolve_scope(_sb(mql=None), ACTOR, [P_OWN, P_SHARED], None)
        self.assertIsNone(sc.mql_cut)

    def test_mql_cut_none_when_rpc_fails(self) -> None:
        sc = resolve_scope(_sb(mql=RuntimeError("boom")), ACTOR, [P_OWN], None)
        self.assertIsNone(sc.mql_cut)

    def test_mql_cut_value(self) -> None:
        sc = resolve_scope(_sb(mql="80.0"), ACTOR, [P_OWN], None)
        self.assertEqual(sc.mql_cut, 80.0)

    def test_mql_rpc_scoped_to_accessible_packs_and_actor(self) -> None:
        sb = _sb()
        resolve_scope(sb, ACTOR, [P_OWN, P_GONE], None)
        call = next(c for c in sb.calls if c[0] == "rpc" and c[1] == "resolve_pack_mql_leadscore_min")
        self.assertEqual(call[2], {"p_user_id": ACTOR, "p_pack_ids": [P_OWN]})

    def test_no_packs_is_empty_scope(self) -> None:
        sb = _sb()
        sc = resolve_scope(sb, ACTOR, [], "x")
        self.assertTrue(sc.is_empty)
        self.assertIsNone(sc.fence_start)
        self.assertEqual([c for c in sb.calls if c[0] == "rpc"], [])

    def test_pack_row_with_wrong_owner_is_dropped(self) -> None:
        # a linha de `packs` contradiz a RPC de acesso: nao entra (defesa em profundidade)
        packs = [{"id": P_OWN, "user_id": "zzz", "name": "x", "date_start": "2026-01-01", "date_stop": "2026-01-02"}]
        sc = resolve_scope(_sb(packs=packs), ACTOR, [P_OWN], None)
        self.assertTrue(sc.is_empty)

    def test_dedupes_and_ignores_blank_ids(self) -> None:
        sc = resolve_scope(_sb(), ACTOR, [P_OWN, " ", P_OWN, ""], None)
        self.assertEqual([p.pack_id for p in sc.packs], [P_OWN])


class TestOpenClose(unittest.TestCase):
    def test_open_scope_payload(self) -> None:
        sb = _sb()
        sc = resolve_scope(sb, ACTOR, [P_OWN, P_SHARED], "Purchase")
        token = open_scope(sb, sc, ttl_seconds=300)
        self.assertEqual(token, "tok-1")
        call = next(c for c in sb.calls if c[1] == "chat_open_scope")
        self.assertEqual(call[2], {
            "p_pairs": sc.pairs,
            "p_conv_key_id": 79,
            "p_mql_cut": 80.0,
            "p_fence_start": "2026-07-07",
            "p_fence_stop": "2026-09-08",
            "p_ttl_seconds": 300,
        })

    def test_open_scope_refuses_empty(self) -> None:
        sc = ChatScope(ACTOR, [], [P_GONE], None, None, None, None, None)
        with self.assertRaises(ValueError):
            open_scope(_sb(), sc, 300)

    def test_close_scope_swallows_errors(self) -> None:
        sb = _FakeSb(rpcs={"chat_close_scope": RuntimeError("rede")})
        scope_mod.close_scope(sb, "tok-1")  # nao levanta: o sweep cobre


if __name__ == "__main__":
    unittest.main()
