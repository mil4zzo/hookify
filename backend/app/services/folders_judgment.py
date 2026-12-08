"""Critério de julgamento guardado na pasta (migration 185) e herdado pelo pack que entra.

O documento da pasta tem a forma do corpo do `POST /analytics/packs/bulk-judgment`
(sem `pack_ids`) e só guarda o que DEFINE valor: limpar um campo na pasta tira a chave,
não grava null — "limpar" não se propaga a pack novo.

A leitura/escrita passa pelas RPCs `resolve_folder_judgment` / `set_folder_judgment`
(papel conferido no banco), nunca por service role: a convenção de /folders é que a
árvore só é escrita por quem tem papel nela.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from postgrest.exceptions import APIError

from app.core.supabase_client import get_supabase_for_user, get_supabase_service
from app.core.supabase_retry import with_postgrest_retry

logger = logging.getLogger(__name__)

_FIELDS = ("mql_leadscore_min", "target_cpr", "lead_economics")


def merge_folder_judgment(stored: Optional[Dict[str, Any]], fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Funde o que a ação em massa pediu (`fields`, já validado) no documento da pasta.

    Valor define; null (ou evento null em `target_cpr`) remove a chave. Devolve None
    quando não sobra nada (a pasta deixa de definir critério).
    """
    out: Dict[str, Any] = {k: v for k, v in (stored or {}).items() if k in _FIELDS and v is not None}
    for key in _FIELDS:
        if key not in fields:
            continue
        value = fields[key]
        if key == "target_cpr" and isinstance(value, dict):
            targets = {k: v for k, v in (out.get("target_cpr") or {}).items()}
            for event, cutoff in value.items():
                if cutoff is None:
                    targets.pop(event, None)
                else:
                    targets[event] = cutoff
            value = targets or None
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out or None


def full_fields(doc: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Preset (217): o documento vira os TRÊS campos — o que ele não tem é limpo (vazio no
    preset = vazio em quem o usa). Gravar com `replace_targets=True`."""
    doc = doc or {}
    return {"mql_leadscore_min": doc.get("mql_leadscore_min"), "target_cpr": doc.get("target_cpr") or None, "lead_economics": doc.get("lead_economics")}


def _rpc(sb, name: str, params: Dict[str, Any]):
    return with_postgrest_retry(f"folders_judgment.{name}", lambda: sb.rpc(name, params).execute()).data


def _rpc_or_http(sb, name: str, params: Dict[str, Any]):
    """RPC das pastas com os erros de regra traduzidos em 4xx (o resto sobe)."""
    from fastapi import HTTPException

    try:
        return _rpc(sb, name, params)
    except APIError as e:
        message = getattr(e, "message", None) or str(e)
        if "folder_forbidden" in message:
            raise HTTPException(status_code=403, detail="Esta acao e so de quem edita esta pasta.")
        if "folder_not_found" in message:
            raise HTTPException(status_code=404, detail="Pasta nao encontrada.")
        if "folder_judgment_governed" in message:
            raise HTTPException(status_code=409, detail=governed_message(None))
        if "folder_has_shared_packs" in message:
            raise HTTPException(status_code=409, detail=shared_packs_message([]))
        if "judgment_shared_pack_conflict" in message:
            raise HTTPException(status_code=409, detail=shared_packs_message([]))
        raise


def save_folder_judgment(token: str, folder_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Guarda na pasta o que a ação em massa aplicou. Quem não edita a pasta recebe 403/404 da RPC."""
    sb = get_supabase_for_user(token)
    current = _rpc_or_http(sb, "resolve_folder_judgment", {"p_folder_id": folder_id, "p_own_only": True})
    merged = merge_folder_judgment(current, fields)
    _rpc_or_http(sb, "set_folder_judgment", {"p_folder_id": folder_id, "p_judgment": merged})
    return merged


def own_folder_judgment(token: str, folder_id: str) -> Optional[Dict[str, Any]]:
    """O critério guardado NA pasta (sem subir): é o que a tela de edição da pasta mostra."""
    return _rpc_or_http(get_supabase_for_user(token), "resolve_folder_judgment", {"p_folder_id": folder_id, "p_own_only": True})


# ── Dono único do critério (migrations 186/187) ─────────────────────────────────
# Se uma pasta (ou ancestral) define critério, nada abaixo dela o edita. O que trava são
# SÓ os campos que a pasta define (no CPR alvo, só os eventos dela): o resto continua do
# pack. Quem manda num pack é a pasta onde o DONO o colocou — o arquivamento de quem
# recebeu o pack compartilhado nunca governa (migration 187).

def governed_message(folder_name: Optional[str]) -> str:
    where = f"pela pasta “{folder_name}”" if folder_name else "por uma pasta acima"
    return f"Este critério é definido {where}. Para mudar, edite o critério dessa pasta."


def shared_packs_message(names: List[Optional[str]]) -> str:
    """Pasta com pack compartilhado dentro nao define criterio (nome None = pack que voce nao enxerga)."""
    shown = [n for n in names if n]
    hidden = len(names) - len(shown)
    what = ", ".join(f"“{n}”" for n in shown[:5])
    if len(shown) > 5:
        what += f" e mais {len(shown) - 5}"
    if hidden and what:
        what += f" e mais {hidden} que voce nao enxerga"
    elif hidden:
        what = f"{hidden} pack(s) que voce nao enxerga"
    lead = f"Esta pasta tem packs compartilhados ({what})" if what else "Esta pasta tem packs compartilhados"
    return lead + " que seguem os criterios de quem os criou. Tire-os da pasta antes de definir os criterios dela."


def archived_packs(token: str, folder_id: str) -> List[Dict[str, Any]]:
    """Packs compartilhados (arquivados por quem os recebeu) na pasta e nas subpastas:
    [{"id", "name"}], name None quando o ator nao enxerga o pack. 403/404 se nao edita a pasta."""
    rows = _rpc_or_http(get_supabase_for_user(token), "judgment_archived_packs", {"p_folder_id": folder_id}) or []
    return [{"id": str(r["pack_id"]), "name": r.get("pack_name")} for r in rows]


def place_conflicts(token: str, folder_id: str, parent_id: Optional[str]) -> List[Dict[str, Any]]:
    """Packs compartilhados dentro da pasta que impedem coloca-la sob `parent_id` (que manda no criterio)."""
    if not parent_id:
        return []
    rows = _rpc_or_http(get_supabase_for_user(token), "judgment_place_conflicts", {"p_folder_id": folder_id, "p_parent_id": parent_id}) or []
    return [{"id": str(r["pack_id"]), "name": r.get("pack_name")} for r in rows]


def pack_governors(user: Dict[str, Any], pack_ids: List[str], *, strict: bool = False) -> Dict[str, Dict[str, Any]]:
    """{pack_id: {"folder_name", "judgment", ...}} só para os packs com campos travados.

    Quem trava: a pasta (186/187) ou, no pack fora de pasta com critério, o preset a que
    ele está vinculado (217) — aí vêm também `preset_id`, `preset_name` e `preset_owned`
    (só o dono do preset o edita). A pasta vence: pack governado por pasta não segue preset.
    `full`: o critério INTEIRO está travado (preset direto, ou pasta que usa preset) — a
    pasta sem preset trava só os campos que define.

    O nome da pasta é None quando ela é de outra pessoa e o ator não a enxerga. Falha de
    leitura NÃO bloqueia (devolve o que conseguiu e registra): a tela já trava os campos, e
    barrar toda edição por uma RPC fora do ar seria pior que deixar passar. `strict` (quem
    ESCREVE em nome de um preset) levanta: tratar pack de pasta como livre o sobrescreveria.
    """
    if not pack_ids:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    try:
        rows = _rpc(get_supabase_for_user(user["token"]), "pack_judgment_governors", {"p_pack_ids": pack_ids}) or []
        out = {
            str(r["pack_id"]): {"folder_name": r.get("folder_name"), "judgment": r.get("judgment") or {}}
            for r in rows if r.get("folder_id")
        }
        folder_of = {str(r["pack_id"]): str(r["folder_id"]) for r in rows if r.get("folder_id")}
        with_preset = {fid: folder_preset(fid, str(user["user_id"])) for fid in set(folder_of.values())}
        for pid, fid in folder_of.items():
            if with_preset[fid]:
                out[pid].update(full=True, folder_preset_name=with_preset[fid].get("name"))
    except Exception:
        if strict:
            raise
        logger.exception("[FOLDERS_JUDGMENT] Nao deu para ler quem governa o criterio dos packs")
    rest = [pid for pid in pack_ids if pid not in out]
    if rest:
        try:
            out.update(preset_governors(str(user["user_id"]), rest))
        except Exception:
            if strict:
                raise
            logger.exception("[FOLDERS_JUDGMENT] Nao deu para ler os presets vinculados aos packs")
    return out


def preset_governors(actor_id: str, pack_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Packs (com acesso do ator) vinculados a um preset: o documento do preset trava os campos dele."""
    from app.services.pack_access import resolve_pack_roles

    visible = list(resolve_pack_roles(actor_id, pack_ids).keys())
    if not visible:
        return {}
    sb = get_supabase_service()
    links = (
        sb.table("packs").select("id,judgment_preset_id").in_("id", visible)
        .not_.is_("judgment_preset_id", "null").execute().data or []
    )
    preset_ids = list({str(r["judgment_preset_id"]) for r in links})
    if not preset_ids:
        return {}
    presets = {
        str(p["id"]): p
        for p in (sb.table("judgment_presets").select("id,user_id,name,judgment").in_("id", preset_ids).execute().data or [])
    }
    # O vínculo só vale se o dono do preset escreve no pack: a coluna é gravável pela RLS de
    # packs, e um vínculo forjado para o id de preset alheio leria o critério de outra conta.
    writers: Dict[str, set] = {}
    for owner in {str(p["user_id"]) for p in presets.values()}:
        owned_links = [str(r["id"]) for r in links if str(presets.get(str(r["judgment_preset_id"]), {}).get("user_id")) == owner]
        roles = resolve_pack_roles(owner, owned_links)
        writers[owner] = {pid for pid, a in roles.items() if a.role in ("dono", "editor")}
    out: Dict[str, Dict[str, Any]] = {}
    for r in links:
        p = presets.get(str(r["judgment_preset_id"]))
        if not p or str(r["id"]) not in writers.get(str(p["user_id"]), set()):
            continue
        out[str(r["id"])] = {
            "folder_name": None,
            "judgment": p.get("judgment") or {},
            "preset_id": str(p["id"]),
            "preset_name": p.get("name"),
            "preset_owned": str(p.get("user_id")) == str(actor_id),
            "full": True,
        }
    return out


def governor_message(governor: Dict[str, Any]) -> str:
    """409 de campo travado, dizendo QUEM trava: o preset ou a pasta."""
    if governor.get("preset_id"):
        return f"Este critério vem do preset “{governor.get('preset_name') or ''}”. Para mudar, edite o preset ou desvincule o pack."
    if governor.get("full"):
        return f"Este critério vem do preset “{governor.get('folder_preset_name') or ''}”, usado pela pasta “{governor.get('folder_name') or ''}”. Para mudar, edite o preset ou desvincule a pasta."
    return governed_message(governor.get("folder_name"))


def folder_preset(folder_id: str, actor_id: str) -> Optional[Dict[str, Any]]:
    """{id, name, owned, judgment} do preset da pasta, ou None (217). `judgment` é o do
    PRESET (o que trava), não o da pasta, que pode ter campos próprios além dele.
    Leitura de service role: quem chama já conferiu o papel na pasta."""
    sb = get_supabase_service()
    rows = sb.table("folders").select("judgment_preset_id").eq("id", folder_id).limit(1).execute().data or []
    preset_id = rows[0].get("judgment_preset_id") if rows else None
    if not preset_id:
        return None
    presets = sb.table("judgment_presets").select("id,name,user_id,judgment").eq("id", preset_id).limit(1).execute().data or []
    if not presets:
        return None
    p = presets[0]
    # Vínculo forjado (coluna gravável pela RLS de folders) não vale: o dono do preset
    # precisa editar a pasta.
    role = sb.rpc("folder_access_role", {"p_folder_id": folder_id, "p_actor": str(p["user_id"])}).execute().data
    if role not in ("dono", "editor"):
        return None
    return {"id": str(p["id"]), "name": p.get("name"), "owned": str(p.get("user_id")) == str(actor_id), "judgment": p.get("judgment") or {}}


def chunks(ids: List[str], size: int = 200):
    """Lotes para `in_` (URL tem teto; ver supabase_in_clause_url_limit)."""
    for i in range(0, len(ids), size):
        yield ids[i:i + size]


def unlink_packs(pack_ids: List[str]) -> None:
    """Solta o vínculo com preset (os valores ficam). Chamado depois de checar o papel."""
    for batch in chunks(list(pack_ids)):
        get_supabase_service().table("packs").update({"judgment_preset_id": None}).in_("id", batch).execute()


def folder_judgment_targets(token: str, folder_id: str) -> List[str]:
    """Packs que uma ação de critério DA PASTA grava, com tudo conferido antes de gravar:
    papel na pasta (403/404), nenhum ancestral já define (dono único, 186) e nenhum pack
    compartilhado dentro (187). A lista é calculada pelo servidor, nunca vem do navegador."""
    from fastapi import HTTPException

    governed = folder_governed_pack_ids(token, folder_id)
    governor = folder_governor(token, folder_id)
    if governor:
        raise HTTPException(status_code=409, detail=governed_message(governor.get("folder_name")))
    shared = archived_packs(token, folder_id)
    if shared:
        raise HTTPException(status_code=409, detail=shared_packs_message([p["name"] for p in shared]))
    return governed


def _same_number(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        return False


def locked_field_changed(fields: Dict[str, Any], judgment: Dict[str, Any]) -> bool:
    """PATCH de UM pack: muda algum campo travado pela pasta? (`target_cpr` é o mapa inteiro.)

    Mandar o mesmo valor da pasta é permitido — a tela do pack manda o formulário todo.
    """
    if "mql_leadscore_min" in judgment and "mql_leadscore_min" in fields:
        if not _same_number(fields["mql_leadscore_min"], judgment["mql_leadscore_min"]):
            return True
    if "lead_economics" in judgment and "lead_economics" in fields:
        if fields["lead_economics"] != judgment["lead_economics"]:
            return True
    locked_events = judgment.get("target_cpr") or {}
    if locked_events and "target_cpr" in fields:
        sent = fields["target_cpr"] or {}
        # Evento travado AUSENTE não é mudança: a tela só manda os eventos do pack, e o
        # preset/pasta pode definir um que o pack não tem. Quem grava repõe o travado
        # (`with_locked_events`); recusar aqui travaria todo save desse pack.
        if any(ev in sent and not _same_number(sent[ev], val) for ev, val in locked_events.items()):
            return True
    return False


def with_locked_events(fields: Dict[str, Any], judgment: Dict[str, Any]) -> Dict[str, Any]:
    """PATCH de UM pack (mapa inteiro de CPR alvo): repõe os eventos travados que o mapa
    enviado não trouxe — senão gravar o mapa os apagaria do pack."""
    locked_events = judgment.get("target_cpr") or {}
    if not locked_events or "target_cpr" not in fields:
        return fields
    return {**fields, "target_cpr": {**(fields["target_cpr"] or {}), **locked_events}}


def strip_locked_fields(fields: Dict[str, Any], judgment: Dict[str, Any]) -> Dict[str, Any]:
    """Ação em massa por seleção: o que sobra do pedido para um pack governado.

    Campos que a pasta define saem; no CPR alvo (patch por evento) saem só os eventos dela.
    `target_cpr: null` (limpar todas as metas) também sai quando a pasta define algum evento:
    limpar apagaria a meta travada.
    """
    out = {k: v for k, v in fields.items() if k not in judgment or k == "target_cpr"}
    locked_events = judgment.get("target_cpr") or {}
    if "target_cpr" in out and locked_events:
        if out["target_cpr"] is None:
            out.pop("target_cpr")
        else:
            rest = {ev: v for ev, v in out["target_cpr"].items() if ev not in locked_events}
            if rest:
                out["target_cpr"] = rest
            else:
                out.pop("target_cpr")
    return out


def folder_governor(token: str, folder_id: str) -> Optional[Dict[str, Any]]:
    """O ANCESTRAL (nunca a própria pasta) que já define critério, ou None."""
    rows = _rpc(get_supabase_for_user(token), "folder_judgment_governor", {"p_folder_id": folder_id, "p_strict": True}) or []
    return rows[0] if rows else None


def folder_governed_pack_ids(token: str, folder_id: str) -> List[str]:
    """Packs que a pasta governa (colocação do dono, na subárvore). 403/404 se o ator não
    edita a pasta — chamado ANTES de gravar qualquer pack."""
    rows = _rpc_or_http(get_supabase_for_user(token), "folder_governed_pack_ids", {"p_folder_id": folder_id}) or []
    return [str(r) for r in rows]


def move_conflicts(token: str, pack_ids: List[str], folder_id: str) -> List[str]:
    """Packs compartilhados com o ator que não podem entrar nesta pasta: ela (ou acima) tem critério."""
    rows = _rpc(get_supabase_for_user(token), "judgment_move_conflicts", {"p_pack_ids": pack_ids, "p_folder_id": folder_id}) or []
    return [str(r) for r in rows]


def reconcile_on_place(user: Dict[str, Any], folder_id: str) -> Dict[str, Any]:
    """Pasta arrastada para dentro de outra que já manda: perde o critério próprio (banco) e os
    packs da subárvore herdam o da nova mãe. Nunca levanta: a pasta já foi movida.

    Devolve `reconciled` (a mãe manda: a tela precisa reler, mesmo sem pack para herdar),
    `inherited` (resultado por pack) e `failed` (a reconciliação quebrou depois do mover: a
    tela avisa, em vez de deixar a pasta calada com dois donos de critério no mesmo galho).
    """
    out: Dict[str, Any] = {"reconciled": False, "inherited": None, "failed": False}
    try:
        sb = get_supabase_for_user(user["token"])
        governor = _rpc(sb, "reconcile_folder_judgment_on_place", {"p_folder_id": folder_id})
        if not governor:
            return out
        out["reconciled"] = True
        pack_ids = folder_governed_pack_ids(user["token"], folder_id)
        if pack_ids:
            out["inherited"] = inherit_folder_judgment(user, folder_id, pack_ids, raise_errors=True)
    except Exception:
        logger.exception("[FOLDERS_JUDGMENT] Pasta %s movida, mas a reconciliacao do criterio falhou", folder_id)
        out["failed"] = True
    return out


def folders_with_judgment(token: str, folder_ids: List[str]) -> set:
    """Quais dessas pastas definem critério (a tela deriva o resto subindo pela árvore)."""
    if not folder_ids:
        return set()
    try:
        return {str(x) for x in (_rpc(get_supabase_for_user(token), "folders_with_judgment", {"p_folder_ids": folder_ids}) or [])}
    except Exception:
        logger.exception("[FOLDERS_JUDGMENT] Nao deu para ler quais pastas definem criterio")
        return set()


def inherit_folder_judgment(
    user: Dict[str, Any], folder_id: str, pack_ids: List[str], raise_errors: bool = False
) -> Optional[List[Dict[str, Any]]]:
    """Aplica aos `pack_ids` recém-chegados o critério da pasta mais próxima que defina um.

    Devolve os resultados por pack (o mesmo formato do bulk) ou None se nada a herdar.
    Nunca levanta: o pack já está na pasta, e falhar aqui não pode desfazer nem mascarar o mover.
    """
    try:
        sb = get_supabase_for_user(user["token"])
        judgment = _rpc(sb, "resolve_folder_judgment", {"p_folder_id": folder_id, "p_own_only": False})
        if not judgment or not pack_ids:
            return None
        # Import tardio: analytics importa este módulo.
        from app.routes import analytics

        fields = {k: v for k, v in judgment.items() if k in _FIELDS}
        if not fields:
            return None
        # Pasta que usa preset: o pack que entra fica com o critério INTEIRO dela (217).
        full = any(g.get("full") for g in pack_governors(user, pack_ids, strict=True).values())
        if full:
            fields = full_fields(judgment)
        results = analytics.apply_judgment_to_packs(str(user["user_id"]), pack_ids, fields, replace_targets=full)
        # A pasta passa a mandar: vínculo com preset no pack que entrou não vale mais (217).
        unlink_packs([r["pack_id"] for r in results if r.get("status") == "updated"])
        return results
    except Exception:
        if raise_errors:
            raise
        logger.exception("[FOLDERS_JUDGMENT] Pack movido, mas a heranca do criterio da pasta %s falhou", folder_id)
        return None
