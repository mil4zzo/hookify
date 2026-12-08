"""Presets de critério (217): o documento guardado e o critério INTEIRO que ele impõe a
quem o usa (vazio no preset = vazio no pack: nada do pack sobra)."""
from app.routes.judgment_presets import preset_doc
from app.services.folders_judgment import full_fields

ECON = {"products": [{"id": "p1"}], "bands": []}


def test_doc_so_guarda_o_que_define():
    assert preset_doc({"mql_leadscore_min": 70, "target_cpr": {"lead": 10, "buy": None}, "lead_economics": None}) == {
        "mql_leadscore_min": 70, "target_cpr": {"lead": 10}}
    assert preset_doc({"target_cpr": {}}) == {}


def test_preset_impoe_os_tres_campos_e_limpa_o_que_nao_tem():
    assert full_fields({"mql_leadscore_min": 70}) == {"mql_leadscore_min": 70, "target_cpr": None, "lead_economics": None}
    assert full_fields({"target_cpr": {"lead": 10}, "lead_economics": ECON}) == {
        "mql_leadscore_min": None, "target_cpr": {"lead": 10}, "lead_economics": ECON}
    assert full_fields({"mql_leadscore_min": 0})["mql_leadscore_min"] == 0  # zero é valor, não vazio


def test_metas_do_preset_substituem_as_do_pack(monkeypatch):
    # O evento "buy" que só o pack tinha sai: o mapa do preset substitui, não funde.
    from app.routes import analytics
    from app.services.pack_access import PackAccess

    monkeypatch.setattr(analytics, "resolve_pack_roles", lambda actor, ids: {i: PackAccess(role="dono", owner_id="u1") for i in ids})
    monkeypatch.setattr(analytics.supabase_repo, "get_packs_target_cpr", lambda ids: {"p1": {"buy": 50, "lead": 9}})
    writes = []
    monkeypatch.setattr(analytics.supabase_repo, "update_pack_judgment", lambda pid, fields, actor: writes.append(fields))
    monkeypatch.setattr(analytics.pack_action_log, "log_pack_action", lambda **kw: None)
    analytics.apply_judgment_to_packs("u1", ["p1"], full_fields({"target_cpr": {"lead": 10}}), replace_targets=True)
    assert writes == [{"mql_leadscore_min": None, "target_cpr": {"lead": 10}, "lead_economics": None}]


# ── _apply_to_packs: pasta vence preset; sem saber quem governa, não grava ──
import pytest

from app.routes import analytics, judgment_presets


class _FakeTable:
    def __init__(self, log):
        self.log, self.call = log, {}

    def update(self, values):
        self.call["values"] = values
        return self

    def in_(self, col, ids):
        self.call["ids"] = list(ids)
        return self

    def eq(self, col, val):
        self.call.setdefault("eq", []).append((col, val))
        return self

    def execute(self):
        self.log.append(self.call)
        return self


@pytest.fixture
def fake_db(monkeypatch):
    log: list = []
    sb = type("SB", (), {"table": lambda self, name: _FakeTable(log)})()
    monkeypatch.setattr(judgment_presets, "get_supabase_service", lambda: sb)
    return log


def test_pack_que_segue_pasta_fica_de_fora_e_perde_o_vinculo(monkeypatch, fake_db):
    gov = {"p2": {"folder_name": "Pasta", "judgment": {"mql_leadscore_min": 1}}, "p3": {"preset_id": "x", "judgment": {}}}
    monkeypatch.setattr(judgment_presets.folders_judgment, "pack_governors", lambda user, ids, strict=False: {i: gov[i] for i in ids if i in gov})
    written = []
    monkeypatch.setattr(analytics, "apply_judgment_to_packs", lambda actor, ids, fields, **kw: written.extend(ids) or [{"pack_id": i, "status": "updated"} for i in ids])
    out = judgment_presets._apply_to_packs({"user_id": "u1", "token": "t"}, "pr1", ["p1", "p2", "p3"], {"mql_leadscore_min": 70}, link=True)
    assert sorted(written) == ["p1", "p3"]  # preset anterior (p3) é trocado; pasta (p2) não
    assert {r["pack_id"]: r["status"] for r in out} == {"p1": "updated", "p2": "skipped", "p3": "updated"}
    assert fake_db[0] == {"values": {"judgment_preset_id": "pr1"}, "ids": ["p1", "p3"]}
    assert fake_db[1]["values"] == {"judgment_preset_id": None} and fake_db[1]["ids"] == ["p2"]


def test_sem_saber_quem_governa_nao_grava(monkeypatch, fake_db):
    def boom(user, ids, strict=False):
        if strict:
            raise RuntimeError("rpc caiu")
        return {}
    monkeypatch.setattr(judgment_presets.folders_judgment, "pack_governors", boom)
    monkeypatch.setattr(analytics, "apply_judgment_to_packs", lambda *a, **kw: pytest.fail("gravou sem saber quem governa"))
    with pytest.raises(RuntimeError):
        judgment_presets._apply_to_packs({"user_id": "u1", "token": "t"}, "pr1", ["p1"], {"mql_leadscore_min": 70}, link=True)
