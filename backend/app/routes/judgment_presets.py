"""Presets de critério de julgamento (migration 217).

Um preset é um critério com nome. Pack ou pasta que o USA fica vinculado: o valor é
copiado nele (toda leitura continua no pack) e o critério INTEIRO fica travado: o que o
preset não define fica VAZIO em quem o usa (homogeneidade — quem usa preset não configura
critério nenhum). Editar o preset regrava a cópia em quem usa. A pasta vence: pack governado por pasta
não segue preset (o vínculo dele cai quando a pasta passa a mandar).

O preset é de quem o criou. Ler passa pelo cliente do usuário (RLS); GRAVAR só por aqui
(service role, filtrando pelo dono): o banco não dá INSERT/UPDATE ao `authenticated`,
porque o documento tem de passar pelo validador (D8) e a edição tem de propagar. Achar
QUEM usa um preset também é service role (o vínculo vive em packs/pastas que a RLS do dono
do preset nem sempre enxerga); gravar nesses packs e pastas confere o papel do ator em cada um.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field

from app.core.auth import get_current_user
from app.core.supabase_client import get_supabase_for_user, get_supabase_service
from app.services import folders_judgment
from app.services.pack_access import assert_pack_role

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/judgment-presets", tags=["judgment-presets"])

_FIELDS = ("mql_leadscore_min", "target_cpr", "lead_economics")
NAME_MAX = 60


class PresetRequest(BaseModel):
    """O critério inteiro do preset (não é patch): campo ausente ou null = VAZIO em quem o usa."""

    name: Optional[str] = Field(default=None, max_length=NAME_MAX)
    mql_leadscore_min: Optional[float] = None
    target_cpr: Optional[Dict[str, float]] = None
    lead_economics: Optional[Any] = None

    model_config = {"extra": "forbid"}


class PresetTargetRequest(BaseModel):
    """Onde usar (ou desvincular): UM pack, ou UMA pasta."""

    pack_id: Optional[str] = None
    folder_id: Optional[str] = None

    model_config = {"extra": "forbid"}


# ── Documento ──────────────────────────────────────────────────────────────────

def preset_doc(fields: Dict[str, Any]) -> Dict[str, Any]:
    """Só as chaves que definem valor (a mesma forma de `folders.judgment`)."""
    out: Dict[str, Any] = {}
    for key in _FIELDS:
        value = fields.get(key)
        if key == "target_cpr":
            value = {k: v for k, v in (value or {}).items() if v is not None} or None
        if value is not None:
            out[key] = value
    return out


def _validated_doc(request: PresetRequest) -> Dict[str, Any]:
    from app.routes.analytics import _validate_judgment_fields

    fields = request.model_dump(exclude_unset=True)
    fields.pop("name", None)
    doc = preset_doc(_validate_judgment_fields(fields))
    if not doc:
        raise HTTPException(status_code=400, detail="O preset precisa definir pelo menos um critério.")
    return doc


def _clean_name(name: Optional[str]) -> str:
    cleaned = " ".join((name or "").split())
    if not cleaned:
        raise HTTPException(status_code=400, detail="Dê um nome ao preset.")
    return cleaned


def _write(op):
    try:
        return op().data
    except APIError as e:
        if "judgment_presets_user_name" in (getattr(e, "message", None) or str(e)):
            raise HTTPException(status_code=409, detail="Você já tem um preset com esse nome.")
        raise


def _linked_ids(table: str, preset_id: str) -> List[str]:
    """Todos os ids vinculados (paginado: o PostgREST corta em 1000 sem avisar)."""
    out: List[str] = []
    sb = get_supabase_service()
    while True:
        page = (
            sb.table(table).select("id").eq("judgment_preset_id", preset_id)
            .order("id").range(len(out), len(out) + 999).execute().data or []
        )
        out += [str(r["id"]) for r in page]
        if len(page) < 1000:
            return out


def _own_preset(token: str, preset_id: str) -> Dict[str, Any]:
    """O preset, se for do ator (RLS); senão 404."""
    rows = (
        get_supabase_for_user(token).table("judgment_presets")
        .select("id,name,judgment,updated_at").eq("id", preset_id).limit(1).execute().data or []
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Preset não encontrado.")
    return rows[0]


# ── Aplicar ────────────────────────────────────────────────────────────────────

def _apply_to_packs(user: Dict[str, Any], preset_id: str, pack_ids: List[str], doc: Dict[str, Any], *, link: bool) -> List[Dict[str, Any]]:
    """Grava o critério inteiro do preset nos packs e (com `link`) os vincula. Pack governado por pasta fica de
    fora (a pasta manda); pack em que o ator não escreve, também — e o vínculo dele cai,
    porque a edição do preset não chega mais nele."""
    from app.routes.analytics import apply_judgment_to_packs

    fields = folders_judgment.full_fields(doc)
    sb = get_supabase_service()
    results: List[Dict[str, Any]] = []
    for batch in folders_judgment.chunks(list(pack_ids)):
        # strict: se não der para saber quem segue pasta, não grava (a pasta venceria).
        by_folder = {
            pid for pid, g in folders_judgment.pack_governors(user, batch, strict=True).items() if not g.get("preset_id")
        }
        free = [pid for pid in batch if pid not in by_folder]
        part: List[Dict[str, Any]] = [{"pack_id": pid, "status": "skipped", "reason": "folder"} for pid in by_folder]
        if free:
            part += apply_judgment_to_packs(str(user["user_id"]), free, fields, replace_targets=True)
        updated = [r["pack_id"] for r in part if r.get("status") == "updated"]
        stale = [r["pack_id"] for r in part if r.get("status") == "skipped"]
        if link and updated:
            sb.table("packs").update({"judgment_preset_id": preset_id}).in_("id", updated).execute()
        if stale:
            sb.table("packs").update({"judgment_preset_id": None}).in_("id", stale).eq("judgment_preset_id", preset_id).execute()
        results += part
    return results


def _apply_to_folder(user: Dict[str, Any], preset_id: str, folder_id: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    """A pasta passa a ter EXATAMENTE o critério do preset, e os packs dela também. A PASTA é gravada antes dos packs: se ela falhar, nada
    nos packs mudou."""
    from app.routes.analytics import apply_judgment_to_packs

    governed = folders_judgment.folder_judgment_targets(user["token"], folder_id)  # 403/404/409 antes de gravar
    folders_judgment._rpc_or_http(get_supabase_for_user(user["token"]), "set_folder_judgment", {"p_folder_id": folder_id, "p_judgment": doc})
    # Depois do critério: o gatilho da 217 solta o vínculo de pasta sem critério.
    get_supabase_service().table("folders").update({"judgment_preset_id": preset_id}).eq("id", folder_id).execute()
    results: List[Dict[str, Any]] = []
    for batch in folders_judgment.chunks(governed):
        part = apply_judgment_to_packs(str(user["user_id"]), batch, folders_judgment.full_fields(doc), replace_targets=True)
        folders_judgment.unlink_packs([r["pack_id"] for r in part if r.get("status") == "updated"])
        results += part
    return {"folder_id": folder_id, "results": results}


def _propagate(user: Dict[str, Any], preset_id: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    """Edição do preset: regrava em cada pasta e pack vinculado. Falha numa pasta não
    derruba as outras (volta em `failed_folders`)."""
    folder_ids = _linked_ids("folders", preset_id)
    pack_ids = _linked_ids("packs", preset_id)

    folders_done: List[str] = []
    failed_folders: List[str] = []
    pack_results: List[Dict[str, Any]] = []
    for folder_id in folder_ids:
        try:
            out = _apply_to_folder(user, preset_id, folder_id, doc)
            pack_results += out["results"]
            folders_done.append(folder_id)
        except HTTPException as e:
            # Sem papel na pasta (403/404) ou ela passou a ser governada por cima (409): a
            # edição nunca mais chegaria nela — solta o vínculo em vez de falhar para sempre.
            if e.status_code in (403, 404, 409):
                get_supabase_service().table("folders").update({"judgment_preset_id": None}).eq("id", folder_id).eq("judgment_preset_id", preset_id).execute()
            logger.warning("[JUDGMENT_PRESET] Preset %s: pasta %s fora da edicao (%s)", preset_id, folder_id, e.status_code)
            failed_folders.append(folder_id)
        except Exception:
            logger.exception("[JUDGMENT_PRESET] Preset %s: a pasta %s nao recebeu a edicao", preset_id, folder_id)
            failed_folders.append(folder_id)
    if pack_ids:
        pack_results += _apply_to_packs(user, preset_id, pack_ids, doc, link=False)
    return {"folders": folders_done, "failed_folders": failed_folders, "results": pack_results}


def _usage(preset_ids: List[str]) -> Dict[str, Dict[str, int]]:
    out = {pid: {"packs": 0, "folders": 0} for pid in preset_ids}
    for pid in preset_ids:
        for table in ("packs", "folders"):
            res = get_supabase_service().table(table).select("id", count="exact", head=True).eq("judgment_preset_id", pid).execute()
            out[pid][table] = res.count or 0
    return out


# ── Rotas ──────────────────────────────────────────────────────────────────────

@router.get("")
def list_presets(user=Depends(get_current_user)):
    rows = (
        get_supabase_for_user(user["token"]).table("judgment_presets")
        .select("id,name,judgment,updated_at").order("name").execute().data or []
    )
    usage = _usage([str(r["id"]) for r in rows])
    return {"presets": [{**r, "usage": usage[str(r["id"])]} for r in rows]}


@router.post("")
def create_preset(request: PresetRequest = Body(...), user=Depends(get_current_user)):
    name = _clean_name(request.name)
    doc = _validated_doc(request)
    rows = _write(lambda: get_supabase_service().table("judgment_presets").insert(
        {"user_id": str(user["user_id"]), "name": name, "judgment": doc}
    ).execute())
    return {"preset": {**rows[0], "usage": {"packs": 0, "folders": 0}}}


@router.patch("/{preset_id}")
def update_preset(preset_id: str, request: PresetRequest = Body(...), user=Depends(get_current_user)):
    """Troca o critério (o documento inteiro) e regrava em todo pack e pasta vinculado."""
    current = _own_preset(user["token"], preset_id)
    update: Dict[str, Any] = {"judgment": _validated_doc(request), "updated_at": datetime.now(timezone.utc).isoformat()}
    if request.name is not None:
        update["name"] = _clean_name(request.name)
    rows = _write(lambda: get_supabase_service().table("judgment_presets").update(update).eq("id", preset_id).eq("user_id", str(user["user_id"])).execute())
    propagated = _propagate(user, preset_id, update["judgment"])
    return {"preset": rows[0] if rows else {**current, **update}, **propagated}


@router.delete("/{preset_id}")
def delete_preset(preset_id: str, user=Depends(get_current_user)):
    """Apaga o preset. Quem o usava fica com os valores, agora próprios (FK SET NULL)."""
    _own_preset(user["token"], preset_id)
    get_supabase_service().table("judgment_presets").delete().eq("id", preset_id).eq("user_id", str(user["user_id"])).execute()
    return {"success": True}


@router.post("/{preset_id}/apply")
def apply_preset(preset_id: str, request: PresetTargetRequest = Body(...), user=Depends(get_current_user)):
    """Usa o preset num pack ou numa pasta: copia o critério e vincula."""
    if bool(request.pack_id) == bool(request.folder_id):
        raise HTTPException(status_code=400, detail="Informe um pack ou uma pasta.")
    doc = _own_preset(user["token"], preset_id).get("judgment") or {}
    if request.folder_id:
        return _apply_to_folder(user, preset_id, request.folder_id, doc)
    assert_pack_role(user["user_id"], request.pack_id)  # dono|editor; viewer -> 403
    results = _apply_to_packs(user, preset_id, [request.pack_id], doc, link=True)
    if results and results[0].get("reason") == "folder":
        raise HTTPException(status_code=409, detail="Este pack segue o critério de uma pasta: use o preset na pasta.")
    return {"results": results}


@router.post("/unlink")
def unlink_preset(request: PresetTargetRequest = Body(...), user=Depends(get_current_user)):
    """Desvincula: os valores ficam e passam a ser próprios do pack (ou da pasta)."""
    if bool(request.pack_id) == bool(request.folder_id):
        raise HTTPException(status_code=400, detail="Informe um pack ou uma pasta.")
    sb = get_supabase_service()
    if request.pack_id:
        assert_pack_role(user["user_id"], request.pack_id)
        sb.table("packs").update({"judgment_preset_id": None}).eq("id", request.pack_id).execute()
    else:
        folders_judgment.folder_governed_pack_ids(user["token"], request.folder_id)  # 403/404 se não edita a pasta
        sb.table("folders").update({"judgment_preset_id": None}).eq("id", request.folder_id).execute()
    return {"success": True}
