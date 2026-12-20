"""Marcacao de tag e do (pack, criativo): o mesmo nome em outro pack nao herda a tag.

Migration 219. O banco e trocado por um duble que so registra o que a rota manda.
"""
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.routes import tags as tags_route
from app.services.pack_access import EntityWriteScope

OWNER = "owner-1"
TAG = "tag-1"


class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.op, self.payload, self.filters = db, table, None, None, {}

    def select(self, *_a, **_k):
        self.op = "select"
        return self

    def upsert(self, rows, on_conflict=None, ignore_duplicates=False):
        self.op, self.payload = "upsert", (rows, on_conflict)
        return self

    def delete(self):
        self.op = "delete"
        return self

    def eq(self, col, val):
        self.filters[col] = val
        return self

    def in_(self, col, vals):
        self.filters[col] = list(vals)
        return self

    def execute(self):
        self.db.calls.append((self.table, self.op, self.payload, dict(self.filters)))
        if self.table == "tags":
            return type("R", (), {"data": [{"id": TAG}]})()
        return type("R", (), {"data": []})()


class _DB:
    def __init__(self):
        self.calls = []

    def table(self, name):
        return _Query(self, name)


@pytest.fixture
def db(monkeypatch):
    fake = _DB()
    monkeypatch.setattr(tags_route, "_client_for", lambda *_a, **_k: fake)
    monkeypatch.setattr(
        tags_route,
        "resolve_entity_pack_scope",
        lambda **_k: EntityWriteScope(
            owner_id=OWNER, is_guest=False, role="dono", pack_ids=("P1", "P2"), allowed_ids=("A", "B")
        ),
    )
    return fake


USER = {"user_id": "actor-1", "token": "t"}


def test_assign_grava_uma_marcacao_por_pack(db):
    payload = tags_route.TagAssignment(tag_ids=[TAG], ad_names=["A", "B"], pack_ids=["P1", "P2"])
    tags_route.assign_tags(payload, user=USER)

    (_, _, (rows, on_conflict), _) = next(c for c in db.calls if c[0] == "ad_tags")
    assert on_conflict == "user_id,pack_id,tag_id,ad_name"
    assert {(r["pack_id"], r["ad_name"]) for r in rows} == {("P1", "A"), ("P1", "B"), ("P2", "A"), ("P2", "B")}
    assert all(r["user_id"] == OWNER and r["created_by"] == "actor-1" for r in rows)


def test_unassign_so_apaga_nos_packs_pedidos(db):
    payload = tags_route.TagAssignment(tag_ids=[TAG], ad_names=["A"], pack_ids=["P1", "P2"])
    tags_route.unassign_tags(payload, user=USER)

    (_, _, _, filters) = next(c for c in db.calls if c[0] == "ad_tags" and c[1] == "delete")
    assert filters["pack_id"] == ["P1", "P2"]
    assert filters["user_id"] == OWNER


def test_sem_escopo_nao_grava(monkeypatch, db):
    monkeypatch.setattr(tags_route, "resolve_entity_pack_scope", lambda **_k: None)
    payload = tags_route.TagAssignment(tag_ids=[TAG], ad_names=["A"], pack_ids=["P1"])
    with pytest.raises(HTTPException) as exc:
        tags_route.assign_tags(payload, user=USER)
    assert exc.value.status_code == 404
    assert not any(c[0] == "ad_tags" for c in db.calls)


def test_pack_ids_e_obrigatorio():
    with pytest.raises(ValidationError):
        tags_route.TagAssignment(tag_ids=[TAG], ad_names=["A"], pack_ids=[])
