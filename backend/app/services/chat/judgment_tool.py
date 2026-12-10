"""Ferramenta `get_judgment_criteria` do Chat Analista: o critério de julgamento de cada pack.

O que o pack guarda para julgar os anúncios dele (a tela de critério do pack): corte de MQL,
meta de CPR por evento e o cadastro da economia do lead — produtos, faixas de nota com a
conversão de cada uma e as VIGÊNCIAS (a partir de uma data, outra tabela). Sem isto o modelo vê
o CPL Max saltar num dia e atribui ao anúncio o que foi o cadastro mudando.

Packs com o mesmo critério saem juntos (o EI.32 são 12 packs e um cadastro só). A linha do
setup (`setup_line`) avisa, de antemão, que o cadastro existe e em que datas muda.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

from app.core.supabase_retry import with_postgrest_retry
from app.services import lead_economics as le
from app.services.chat.scope import ChatScope

logger = logging.getLogger(__name__)

TOOL_NAME = "get_judgment_criteria"

TOOL_DEFINITION: dict = {
    "name": TOOL_NAME,
    "description": (
        "Criterio de julgamento dos packs da conversa, como o usuario cadastrou: corte de MQL, meta de CPR por "
        "evento e o cadastro da economia do lead (produtos com ticket, margem de contribuicao e meta de margem; "
        "faixas de nota com a conversao de cada uma; ajustes; e as vigencias, datas a partir das quais vale "
        "outra tabela). Packs com o mesmo criterio vem juntos. Use para explicar POR QUE o CPL Max ou a margem "
        "sao esses, ou mudaram numa data, antes de atribuir a mudanca ao anuncio."
    ),
    "input_schema": {"type": "object", "properties": {}},
}


def load(sb: Any, scope: ChatScope) -> list[dict]:
    """Os packs da conversa, na ordem dela, com o critério já normalizado (leitura tolerante)."""
    ids = [p.pack_id for p in scope.packs]
    res = with_postgrest_retry(
        "chat:judgment:packs",
        lambda: sb.table("packs").select("id, mql_leadscore_min, target_cpr, lead_economics").in_("id", ids).execute(),
    )
    found = {str(r["id"]): r for r in (res.data or []) if isinstance(r, dict) and r.get("id")}
    return [{"nome": p.name, "mql": (found.get(p.pack_id) or {}).get("mql_leadscore_min"),
             "target_cpr": (found.get(p.pack_id) or {}).get("target_cpr") or None,
             "economics": le.normalize_lead_economics((found.get(p.pack_id) or {}).get("lead_economics"))}
            for p in scope.packs]


def _pct(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x * 100, 4)


def _bands(bands: list[dict], products: dict[str, str]) -> list[dict]:
    out = []
    for i, b in enumerate(bands):
        nxt = bands[i + 1]["min"] if i + 1 < len(bands) else None
        out.append({"nota_de": b["min"], "nota_ate_antes_de": nxt,
                    "produto": products.get(b["product"], b["product"]), "conversao_pct": _pct(b["conversion"])})
    return out


def _economics_out(cfg: dict) -> dict:
    products = {p["id"]: p["name"] for p in cfg["products"]}
    out: dict[str, Any] = {
        "produtos": [{"nome": p["name"], "ticket": p["ticket"], "margem_contribuicao_pct": _pct(p["contribution_margin"]),
                      "meta_margem_pct": _pct(p["target_margin"])} for p in cfg["products"]],
        "vigencias": [{"a_partir_de": "inicio", "faixas": _bands(cfg["bands"], products)}]
                     + [{"a_partir_de": p["start"], "faixas": _bands(p["bands"], products)} for p in cfg.get("periods") or []],
    }
    adj = {k: v for k, v in (("fatia_do_gasto_do_pack_pct", _pct(cfg.get("pack_spend_share"))),
                             ("cobertura_de_vendas_pct", _pct(cfg.get("sales_coverage"))),
                             ("imposto_sobre_anuncio_pct", _pct(cfg.get("ad_tax")))) if v is not None}
    if adj:
        out["ajustes"] = adj
    return out


def _group_key(p: dict) -> tuple:
    eco = p["economics"]
    return (le.lead_economics_semantic_key(eco) if eco else None, p["mql"], repr(sorted((p["target_cpr"] or {}).items())))


def run(packs: list[dict]) -> dict:
    groups: dict[tuple, list[dict]] = {}
    for p in packs:
        groups.setdefault(_group_key(p), []).append(p)
    out = []
    for members in groups.values():
        first = members[0]
        g: dict[str, Any] = {"packs": [m["nome"] for m in members], "corte_mql": first["mql"]}
        if first["target_cpr"]:
            g["meta_cpr_por_evento"] = first["target_cpr"]
        g["economia_do_lead"] = _economics_out(first["economics"]) if first["economics"] else None
        out.append(g)
    return {
        "criterios": out,
        "como_ler": ("Faixa: lead com nota >= nota_de (e < nota_ate_antes_de) converte em `produto` com "
                     "conversao_pct. O lead vale a media das faixas pela mistura de notas; CPL Max e quanto se pode "
                     "pagar por ele mantendo a meta de margem. Em cada vigencia vale a tabela dela."),
    }


def setup_line(packs: list[dict]) -> Optional[str]:
    """Uma linha para o setup da conversa: o cadastro existe? em que datas muda?"""
    if not packs:
        return None
    with_eco = [p for p in packs if p["economics"]]
    if not with_eco:
        return ("Economia do lead (CPL Max, margem): nenhum pack desta conversa tem cadastro — essas métricas "
                "não existem aqui.")
    distinct = {le.lead_economics_semantic_key(p["economics"]): p for p in with_eco}
    starts = sorted({per["start"] for p in with_eco for per in p["economics"].get("periods") or []})
    parts = [f"Economia do lead (CPL Max, margem): cadastrada em {len(with_eco)} de {len(packs)} packs"
             + (f" ({len(distinct)} cadastros diferentes)" if len(distinct) > 1 else "")]
    missing = [p["nome"] for p in packs if not p["economics"]]
    if missing:
        parts.append("sem cadastro: " + ", ".join(missing[:10]) + (" e outros" if len(missing) > 10 else ""))
    if starts:
        parts.append("VIGÊNCIAS — o cadastro muda em " + ", ".join(starts) + ": nessas datas o CPL Max e a margem "
                     "mudam por causa do cadastro, sem o anúncio mudar; ao comparar no tempo, compare dentro da "
                     "mesma vigência")
    parts.append("produtos, faixas e conversões: get_judgment_criteria")
    return "; ".join(parts) + "."


def setup_line_for(sb: Any, scope: ChatScope) -> Optional[str]:
    """A linha do setup, lendo o banco. Falha de leitura tira só a linha, nunca a conversa."""
    try:
        return setup_line(load(sb, scope))
    except Exception:  # noqa: BLE001
        logger.warning("[chat] nao consegui ler o criterio dos packs para o setup", exc_info=True)
        return None


async def execute(scope: ChatScope, sb: Any, inp: dict, outcome_cls: Any) -> Any:
    import asyncio

    t0 = time.perf_counter()
    packs = await asyncio.to_thread(load, sb, scope)
    payload = run(packs)
    return outcome_cls(TOOL_NAME, True, payload, int((time.perf_counter() - t0) * 1000), "lendo o criterio dos packs",
                       rows=len(payload["criterios"]), input_summary={})
