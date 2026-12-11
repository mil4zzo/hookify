"""Perfil dos dados dos packs, no texto da ferramenta `contexto` do MCP.

Poupa as consultas exploratorias que o modelo do cliente fazia logo depois do `contexto`
(quantos anuncios, que dias, quanto gastou, ha lead com nota, qual o mix de midia).

Fonte: a PROPRIA view `ad_daily`, pelo sandbox, com o token do escopo — o numero e o que um
`run_query` daria (mesma regra de pack, cerca, `mql` e `resultados`). Nao usa `packs.stats`:
mede outra coisa (diverge do rollup, p.ex. gasto 0,3% maior no EI.29 do lab) e nao tem leads.

Custo (lab, disco frio, paginas lidas): a consulta principal custa ~1.700 paginas por pack de
16 mil linhas-dia e ~9.000 em 12 packs (117 mil linhas) — a ordem de uma soma simples sobre
`ad_daily`, que em producao frio levou 10 s (EI.32). Por isso: teto PROPRIO
(CHAT_PROFILE_TIMEOUT_S, 6 s), uma tentativa so, e a consulta roda junto com o resto do
`contexto`. Se estourar, o contexto sai sem o perfil — e as paginas que ela leu ja aquecem o
proximo `run_query`. O mix de midia (join com `ads` por linha: +800 paginas e 2x o CPU) vai
numa segunda consulta, so se a principal foi rapida.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from app.core import config
from app.services.chat import sandbox
from app.services.chat.scope import ChatScope

logger = logging.getLogger(__name__)

# Acima disto o texto traz so o total (200 packs x ~300 caracteres entrariam no contexto do modelo).
MAX_PACK_LINES = 15

# `grouping sets`: uma varredura entrega cada pack e o total. Com impressions > 0 = "teve entrega"
# (dicionario: agrupado por nome; impressoes nunca sao negativas, entao o filter equivale ao having).
_SQL = """
with a as (
  select pack_id, grouping(pack_id) as tot,
    min(dia) filter (where impressions > 0) as d0,
    max(dia) filter (where impressions > 0) as d1,
    count(distinct anuncio) filter (where impressions > 0) as anuncios,
    count(distinct campaign_id) filter (where impressions > 0) as campanhas,
    count(distinct adset_id) filter (where impressions > 0) as conjuntos,
    max(moeda) as moeda, count(distinct moeda) as moedas,
    sum(spend) as gasto, sum(leads) as leads, sum(mql) as mql, sum(resultados) as resultados
  from ad_daily group by grouping sets ((pack_id), ())
)
select a.*, k.mql_leadscore_min from a left join packs k on k.pack_id = a.pack_id where {keep}
"""

# O mix de midia e a parte cara: `tipo_midia` vem de um join com `ads` POR LINHA (lab, 12 packs
# quentes: 2,6 s com ele, 1,2 s sem; frio, +800 paginas por pack de 16 mil linhas). Segunda
# consulta, so quando a primeira foi rapida (disco quente e pack pequeno).
_MEDIA_SQL = """
with a as (
  select pack_id, grouping(pack_id) as tot,
    sum(spend) filter (where tipo_midia = 'video') as gasto_video,
    sum(spend) filter (where tipo_midia = 'image') as gasto_imagem
  from ad_daily group by grouping sets ((pack_id), ())
)
select * from a where {keep}
"""
MEDIA_ONLY_IF_CORE_UNDER_MS = 1000
MEDIA_TIMEOUT_S = 3

_UNAVAILABLE = "Perfil dos dados: não veio desta vez (consulta lenta ou indisponível). Siga sem ele; `run_query` responde o que faltar."


def _keep(n_packs: int) -> str:
    """Quais linhas voltam: 1 pack = so ele; muitos = so o total; senao cada pack e o total."""
    return "tot = 0" if n_packs == 1 else "tot = 1" if n_packs > MAX_PACK_LINES else "true"


def _sql(n_packs: int) -> str:
    return _SQL.format(keep=_keep(n_packs))


def _media_sql(n_packs: int) -> str:
    return _MEDIA_SQL.format(keep=_keep(n_packs))


def _n(v: Any, dec: int = 0) -> str:
    """Numero no estilo brasileiro: 1.234.567,89."""
    s = f"{float(v or 0):,.{dec}f}"
    return s.replace(",", "_").replace(".", ",").replace("_", ".")


def _pct(part: Any, whole: float) -> int:
    return round(float(part or 0) * 100 / whole)


def _line(label: str, r: dict, scope: ChatScope, *, total: bool) -> str:
    if not r.get("d0"):
        return f"- {label}: sem entrega no histórico."
    parts = [f"{r['d0']} a {r['d1']}", f"{_n(r['anuncios'])} anúncios (por nome)",
             f"{_n(r['campanhas'])} campanhas e {_n(r['conjuntos'])} conjuntos com entrega"]
    gasto = float(r.get("gasto") or 0)
    moeda = r.get("moeda") or ""
    if int(r.get("moedas") or 0) > 1:
        parts.append("gasto em moedas diferentes (não some)")
    else:
        parts.append(f"gasto {_n(gasto, 2)} {moeda}".strip())
    leads = float(r.get("leads") or 0)
    if leads <= 0:
        parts.append("sem leads com nota")
    elif r.get("mql") is not None:
        cut = f", corte ≥ {r['mql_leadscore_min']:g}" if r.get("mql_leadscore_min") is not None else ""
        parts.append(f"{_n(leads)} leads com nota ({_n(r['mql'])} MQL{cut})")
    else:
        parts.append(f"{_n(leads)} leads com nota (MQL indisponível: " + (
            "cortes diferentes entre os packs ou pack sem corte)" if total else "pack sem corte de MQL)"))
    if scope.action_key and scope.conv_key_id is not None:
        parts.append(f"{_n(r.get('resultados'))} resultados de {scope.action_key.split(':', 1)[-1]}")
    video, image = float(r.get("gasto_video") or 0), float(r.get("gasto_imagem") or 0)
    if gasto > 0 and (video or image):
        pv, pi = _pct(video, gasto), _pct(image, gasto)
        mix = f"vídeo {pv}% / imagem {pi}%" + (f" / formato desconhecido {100 - pv - pi}%" if 100 - pv - pi > 0 else "")
        parts.append(f"gasto por mídia: {mix}")
    return f"- {label}: " + " · ".join(parts) + "."


def render(scope: ChatScope, rows: list[dict]) -> str:
    out = ["Perfil dos dados (histórico inteiro dos packs, não só o período da conversa; "
           "\"com entrega\" = impressões > 0; mesma fonte e regras de `ad_daily`):"]
    by_pack = {str(r["pack_id"]): r for r in rows if not r.get("tot")}
    total = next((r for r in rows if r.get("tot")), {})
    if len(scope.packs) <= MAX_PACK_LINES:       # pack sem nenhuma linha em ad_daily nao volta do group by
        for p in sorted(scope.packs, key=lambda p: p.name.lower()):
            out.append(_line(p.name, by_pack.get(p.pack_id, {}), scope, total=False))
    if len(scope.packs) > 1:
        out.append(_line("Total (anúncios contados sem repetir entre packs)", total, scope, total=True))
        if len(scope.packs) > MAX_PACK_LINES:
            out.append(f"  ({len(scope.packs)} packs: o detalhe por pack sai de `run_query`, agrupando por `pack_id`.)")
    return "\n".join(out)


async def profile_text(scope: ChatScope) -> str:
    """O bloco do perfil, ou a linha dizendo que nao veio. Nunca levanta: perfil e opcional."""
    try:
        if not scope.token:
            return _UNAVAILABLE
        res = await sandbox.run_query(_sql(len(scope.packs)), scope.token, timeout_s=config.CHAT_PROFILE_TIMEOUT_S)
        if not res.ok:
            logger.warning("[mcp] perfil dos dados sem resultado: %s", res.sqlstate)
            return _UNAVAILABLE
        rows = res.rows
        if res.duration_ms <= MEDIA_ONLY_IF_CORE_UNDER_MS:
            media = await sandbox.run_query(_media_sql(len(scope.packs)), scope.token, timeout_s=MEDIA_TIMEOUT_S)
            if media.ok:
                by_key = {(m["pack_id"], m["tot"]): m for m in media.rows}
                rows = [{**r, **{k: v for k, v in by_key.get((r["pack_id"], r["tot"]), {}).items() if k.startswith("gasto_")}}
                        for r in rows]
        return render(scope, rows)
    except Exception:  # noqa: BLE001 — o contexto nao pode cair por causa de um resumo
        logger.exception("[mcp] perfil dos dados falhou")
        return _UNAVAILABLE
