"""Sync on-focus: os pais vêm dos anúncios do pack, não dos edges da conta inteira.

Auditoria de 08/12: ler campanhas e conjuntos da conta INTEIRA a cada 5 min por pack era
56% das chamadas à Meta (maior conta: 27 páginas de pais para gravar os ~660 pais dos
anúncios do pack). Agora:
- pack com filtro: status e pais numa leitura só (`fetch_status_with_parents`), sem edges;
- pais já gravados por outro pack do mesmo silo no request não vão de novo;
- pack sem filtro (= a conta inteira): edges da conta, 1x por conta, como antes;
- conta já coberta pelos edges: o pack com filtro lê só o status (sem expansão);
- Meta recusa a expansão ("reduce the amount of data"): status leve + edges, como antes;
- caches do request por silo: dono e convidado na mesma conta gravam cada um os seus.
"""
import unittest
from unittest import mock

import requests

from app.routes import facebook as FB
from app.services.ads_enricher import AdsEnricher

U = "u1"


def _camp(cid):
    return {"id": cid, "effective_status": "ACTIVE", "daily_budget": "1000"}


def _adset(sid, cid):
    return {"id": sid, "effective_status": "PAUSED", "campaign_id": cid}


def _filtro(v):
    return [{"field": "ad.name", "operator": "CONTAIN", "value": v}]


class _Enricher:
    def __init__(self):
        self.calls = []

    def fetch_status_with_parents(self, act_id, filters):
        self.calls.append(("anuncios+pais", act_id))
        # p1 e p2 dividem a campanha c1; p2 traz também c2/s2.
        if filters[0]["value"] == "p1":
            return {"a1": "ACTIVE"}, {"campaigns": {"c1": _camp("c1")}, "adsets": {"s1": _adset("s1", "c1")}}
        return {"a2": "ACTIVE"}, {"campaigns": {"c1": _camp("c1"), "c2": _camp("c2")},
                                  "adsets": {"s2": _adset("s2", "c2")}}

    def fetch_status_by_filter(self, act_id, filters):
        self.calls.append(("so-status", act_id))
        return [{"id": "a1", "effective_status": "paused"}]

    def fetch_parent_entities(self, act_id):
        self.calls.append(("edges", act_id))
        return {"campaigns": {"c9": _camp("c9")}, "adsets": {}}

    project_parent_entities = staticmethod(AdsEnricher.project_parent_entities)


class _Rodada:
    """Roda a rota com Meta e banco falsos e guarda o que foi lido e gravado."""

    def __init__(self, packs, donos=None, enr=None):
        self.enr = enr or _Enricher()
        self.pais = []      # (silo, entities projetadas) por chamada de upsert
        self.status = []    # (silo, statuses) por chamada de _write_local_statuses

        def _upsert(jwt, user_id, entities, **kw):
            self.pais.append((user_id, entities))
            return 0

        def _write(*, user_jwt, user_id, statuses):
            self.status.append((user_id, dict(statuses)))
            return []

        donos = donos or {}
        sb_svc = mock.MagicMock()
        sb_svc.table.return_value.select.return_value.eq.return_value.in_.return_value.execute.return_value.data = packs
        api = mock.Mock(access_token="tok")
        api.get_entity_statuses_for_account.return_value = {"status": "success", "statuses": {"a9": "ACTIVE"}}
        with mock.patch.object(FB.supabase_repo, "resolve_pack_owner_map",
                               return_value={p["id"]: donos.get(p["id"], U) for p in packs}), \
             mock.patch.object(FB, "get_supabase_service", return_value=sb_svc), \
             mock.patch.object(FB, "get_facebook_token_for_user", return_value="tok"), \
             mock.patch.object(FB, "get_facebook_token_for_silo", return_value="tok"), \
             mock.patch.object(FB, "GraphAPI", return_value=api), \
             mock.patch.object(FB, "_reservar_slots_de_status_sync", side_effect=lambda sb, ids, n: set(ids)), \
             mock.patch.object(FB, "_write_local_statuses", side_effect=_write), \
             mock.patch.object(FB, "_sb_for", return_value=None), \
             mock.patch.object(FB.supabase_repo, "upsert_parent_entities", side_effect=_upsert), \
             mock.patch("app.services.ads_enricher.get_ads_enricher", return_value=self.enr):
            self.res = FB.sync_packs_status(FB.StatusSyncRequest(pack_ids=[p["id"] for p in packs]),
                                            user={"user_id": U, "token": "jwt"})

    @property
    def calls(self):
        return self.enr.calls

    @property
    def ids_gravados(self):
        return [{k: sorted(v) for k, v in ent.items()} for _, ent in self.pais]


class TestPaisDoSync(unittest.TestCase):
    def test_pack_com_filtro_nao_le_os_edges_da_conta(self):
        r = _Rodada([
            {"id": "p1", "adaccount_id": "act_1", "filters": _filtro("p1")},
            {"id": "p2", "adaccount_id": "act_1", "filters": _filtro("p2")},
        ])
        self.assertEqual(r.res["synced"], ["p1", "p2"])
        self.assertNotIn(("edges", "act_1"), r.calls)
        # c1 já foi com o p1: o p2 grava só o que é novo.
        self.assertEqual(r.ids_gravados, [{"campaigns": ["c1"], "adsets": ["s1"]},
                                          {"campaigns": ["c2"], "adsets": ["s2"]}])

    def test_grava_status_e_valores_projetados_dos_pais(self):
        r = _Rodada([{"id": "p1", "adaccount_id": "act_1", "filters": _filtro("p1")}])
        self.assertEqual(r.status, [(U, {"a1": "ACTIVE"})])
        _, ent = r.pais[0]
        self.assertEqual(ent["campaigns"]["c1"]["daily_budget"], 1000)
        self.assertEqual(ent["campaigns"]["c1"]["budget_mode"], "cbo")
        self.assertEqual(ent["adsets"]["s1"]["campaign_id"], "c1")
        self.assertEqual(ent["adsets"]["s1"]["effective_status"], "PAUSED")

    def test_pack_sem_filtro_le_os_edges_uma_vez_por_conta(self):
        r = _Rodada([
            {"id": "p3", "adaccount_id": "act_2", "filters": []},
            {"id": "p4", "adaccount_id": "act_2", "filters": None},
        ])
        self.assertEqual(r.res["synced"], ["p3", "p4"])
        self.assertEqual([c for c in r.calls if c[0] == "edges"], [("edges", "act_2")])
        self.assertEqual(r.ids_gravados, [{"campaigns": ["c9"], "adsets": []}])

    def test_pack_com_filtro_depois_sem_filtro_ainda_le_os_edges(self):
        r = _Rodada([
            {"id": "p1", "adaccount_id": "act_1", "filters": _filtro("p1")},
            {"id": "p3", "adaccount_id": "act_1", "filters": []},
        ])
        self.assertIn(("edges", "act_1"), r.calls)
        self.assertEqual(r.ids_gravados, [{"campaigns": ["c1"], "adsets": ["s1"]},
                                          {"campaigns": ["c9"], "adsets": []}])

    def test_conta_coberta_pelos_edges_le_so_status(self):
        r = _Rodada([
            {"id": "p3", "adaccount_id": "act_1", "filters": []},
            {"id": "p1", "adaccount_id": "act_1", "filters": _filtro("p1")},
        ])
        self.assertIn(("so-status", "act_1"), r.calls)
        self.assertNotIn(("anuncios+pais", "act_1"), r.calls)
        self.assertEqual(r.status[-1], (U, {"a1": "PAUSED"}))
        self.assertEqual(r.ids_gravados, [{"campaigns": ["c9"], "adsets": []}])

    def test_dois_silos_na_mesma_conta_gravam_cada_um_os_seus(self):
        # Dono e convidado com packs na mesma conta: parent_entities é (user_id, entity_id).
        r = _Rodada([
            {"id": "p1", "adaccount_id": "act_1", "filters": _filtro("p1")},
            {"id": "p2", "adaccount_id": "act_1", "filters": _filtro("p1")},
        ], donos={"p2": "u2"})
        self.assertEqual([u for u, _ in r.pais], [U, "u2"])
        self.assertEqual(r.ids_gravados[0], r.ids_gravados[1])

    def test_sem_expansao_recua_para_os_edges(self):
        enr = _Enricher()
        enr.fetch_status_with_parents = lambda act_id, f: ({"a1": "ACTIVE"}, None)
        r = _Rodada([{"id": "p1", "adaccount_id": "act_1", "filters": _filtro("p1")}], enr=enr)
        self.assertEqual(r.calls, [("edges", "act_1")])
        self.assertEqual(r.ids_gravados, [{"campaigns": ["c9"], "adsets": []}])


class TestLeituraComPais(unittest.TestCase):
    def test_pais_expandidos_pedem_os_mesmos_campos_dos_edges(self):
        # Os campos dos edges foram validados no SDK; a expansão tem de pedir os mesmos,
        # senão a comparação com parent_entities acha mudança (ou perde uma) a cada sync.
        f = AdsEnricher._STATUS_WITH_PARENTS_FIELDS
        self.assertIn("campaign{" + AdsEnricher._PARENT_EDGE_FIELDS["campaigns"] + "}", f)
        self.assertIn("adset{" + AdsEnricher._PARENT_EDGE_FIELDS["adsets"] + "}", f)

    def test_separa_status_e_pais(self):
        enr = AdsEnricher.__new__(AdsEnricher)
        rows = [{"id": "a1", "effective_status": "active", "campaign": _camp("c1"), "adset": _adset("s1", "c1")},
                {"id": "a2", "effective_status": None, "campaign": _camp("c1")}]
        with mock.patch.object(AdsEnricher, "_fetch_by_filter_paginated", return_value=rows) as f:
            statuses, pais = enr.fetch_status_with_parents("act_1", _filtro("x"))
        self.assertEqual(statuses, {"a1": "ACTIVE", "a2": None})
        self.assertEqual({k: sorted(v) for k, v in pais.items()}, {"campaigns": ["c1"], "adsets": ["s1"]})
        self.assertTrue(f.call_args.kwargs["allow_empty_filters"])

    def test_meta_pede_menos_dados_recua_para_so_status(self):
        enr = AdsEnricher.__new__(AdsEnricher)
        texto = '{"error":{"code":1,"message":"Please reduce the amount of data you are asking for"}}'
        erro = requests.exceptions.HTTPError(response=mock.Mock(text=texto))
        with mock.patch.object(AdsEnricher, "_fetch_by_filter_paginated",
                               side_effect=[erro, [{"id": "a1", "effective_status": "active"}]]) as f:
            statuses, pais = enr.fetch_status_with_parents("act_1", _filtro("x"))
        self.assertEqual((statuses, pais), ({"a1": "ACTIVE"}, None))
        self.assertEqual(f.call_args.args[1], "id,effective_status")

    def test_outro_erro_da_meta_sobe(self):
        enr = AdsEnricher.__new__(AdsEnricher)
        erro = requests.exceptions.HTTPError(response=mock.Mock(text='{"error":{"code":17}}'))
        with mock.patch.object(AdsEnricher, "_fetch_by_filter_paginated", side_effect=erro):
            with self.assertRaises(requests.exceptions.HTTPError):
                enr.fetch_status_with_parents("act_1", _filtro("x"))


if __name__ == "__main__":
    unittest.main()
