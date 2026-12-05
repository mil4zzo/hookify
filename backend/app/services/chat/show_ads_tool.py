"""Ferramenta `show_ads` do Chat Analista: a FICHA de um anúncio ("como está o X?") ou a
COMPARAÇÃO lado a lado de 2 a 3 ("compara X com Y"), desenhadas pela tela.

Um anúncio é o NOME (a chave da aba Criativos do Manager). A miniatura e o vídeo vêm da
variação que mais gastou no período (`list_ads_tool.top_variation`).

A ficha mostra cada número contra o do período inteiro (todos os anúncios da conversa) —
uma consulta só: `grouping sets ((anuncio), ())` dá as linhas de cada nome e o total.
"""
from __future__ import annotations

import time
from typing import Any

from app.services.chat import media, sandbox
from app.services.chat.widgets import better
from app.services.chat.criteria import EVENT_METRICS, metric_specs
from app.services.chat.lead_economics_tool import _InputError, _periods
from app.services.chat.list_ads_tool import _shown, column_type, top_variation
from app.services.chat.manager_link import manager_link
from app.services.chat.scope import ChatScope

TOOL_NAME = "show_ads"
MAX_ADS = 3
# Primeira linha é a que decide (gasto, CPMQL, CPR); sem corte de MQL, o CPMQL some.
WITH_MQL = ["spend", "cpmql", "cpr", "hook", "website_ctr", "mqls"]
WITHOUT_MQL = ["spend", "cpr", "results", "hook", "website_ctr", "cpm"]

TOOL_DEFINITION: dict = {
    "name": TOOL_NAME,
    "description": (
        "Mostra 1 a 3 anuncios (pelo NOME) como a TELA desenha: com 1, a ficha (miniatura com play e "
        "seis numeros contra o periodo inteiro); com 2 ou 3, a comparacao lado a lado (o melhor de cada "
        "linha marcado). Use para 'como esta o X?' e 'compara X com Y'. Os numeros voltam para voce "
        "comentar; nao os redigite em tabela."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "anuncios": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": MAX_ADS,
                         "description": "Nomes exatos (coluna `anuncio`)."},
            "inicio": {"type": "string", "description": "AAAA-MM-DD (o periodo da conversa se a pergunta nao der outro)."},
            "fim": {"type": "string", "description": "AAAA-MM-DD, inclusivo."},
        },
        "required": ["anuncios", "inicio", "fim"],
    },
}


def _sql(keys: list[str], has_event: bool) -> str:
    specs = metric_specs()
    cols = ", ".join(f'({"NULL::numeric" if k in EVENT_METRICS and not has_event else specs[k].formula}) as "{k}"'
                     for k in keys)
    return (
        f"select anuncio as nome, grouping(anuncio) as _todos, {cols},\n"
        "  case when count(distinct moeda) = 1 then min(moeda) end as moeda\n"
        "from ad_daily where dia between $1::date and $2::date\n"
        "group by grouping sets ((anuncio), ())\n"
        "having grouping(anuncio) = 1 or anuncio = any($3::text[])"
    )


_STATUS_SQL = """
select anuncio, bool_or(status = 'ACTIVE') as ativo, max(tipo_midia) as tipo_midia
from ads where anuncio = any($1::text[]) group by anuncio"""


async def run(scope: ChatScope, sb: Any, inp: dict) -> tuple[dict, dict]:
    periods, notes = _periods({"inicio": inp.get("inicio"), "fim": inp.get("fim")}, scope)
    start, stop = periods[0]
    raw = inp.get("anuncios")
    names = list(dict.fromkeys(str(x).strip() for x in (raw if isinstance(raw, list) else [raw]) if str(x or "").strip()))
    if not names:
        raise _InputError("Informe `anuncios`: de 1 a 3 nomes exatos da coluna `anuncio`.")
    if len(names) > MAX_ADS:
        notes.append(f"So os {MAX_ADS} primeiros foram mostrados.")
        names = names[:MAX_ADS]
    has_event = scope.action_key is not None
    keys = list(dict.fromkeys(WITH_MQL + WITHOUT_MQL))
    res = await sandbox.run_query(_sql(keys, has_event), scope.token, [start, stop, names])
    if not res.ok:
        raise RuntimeError(f"{res.sqlstate}: {res.error}")
    specs = metric_specs()
    total = next((r for r in res.rows if r.get("_todos") == 1), {})
    by_name = {str(r["nome"]): r for r in res.rows if r.get("_todos") == 0}
    keys = WITH_MQL if total.get("cpmql") is not None else WITHOUT_MQL
    missing = [n for n in names if n not in by_name]
    names = [n for n in names if n in by_name]
    if not names:
        raise _InputError("Nenhum desses anuncios teve entrega no periodo: " + ", ".join(missing)
                          + ". Confira o nome exato (coluna `anuncio`) ou o periodo.")
    ids = await top_variation(scope, names, start, stop)
    thumbs = await media.thumbnails(sb, scope.owners, list(ids.values()))
    st = await sandbox.run_query(_STATUS_SQL, scope.token, [names])
    status = {str(r["anuncio"]): r for r in st.rows} if st.ok else {}

    ads = []
    for n in names:
        r, s = by_name[n], status.get(n, {})
        ad: dict[str, Any] = {"nome": n, "valores": {k: _shown(r.get(k), specs[k].ratio) for k in keys}}
        for k, v in (("moeda", r.get("moeda")), ("ad_id", ids.get(n)), ("thumb", thumbs.get(ids.get(n, ""))), ("ativo", s.get("ativo")), ("tipo_midia", s.get("tipo_midia"))):
            if v is not None:
                ad[k] = v
        ads.append(ad)
    avg = {k: _shown(total.get(k), specs[k].ratio) for k in keys}
    metrics = [{"campo": k, "rotulo": specs[k].label, "tipo": column_type(k), "melhor": better(k)} for k in keys]
    rules = {"logic": "OR", "conditions": [{"type": "condition", "field": "ad_name", "operator": "equals", "value": n}
                                           for n in names]}
    link = manager_link(scope, start, stop, tab="por-anuncio", rules=rules)

    payload: dict[str, Any] = {
        "inicio": start.isoformat(), "fim": stop.isoformat(),
        "metricas": {m["campo"]: f"{m['rotulo']} ({'%' if m['tipo'] == 'percent' else 'moeda' if m['tipo'] == 'money' else 'numero'})"
                     for m in metrics},
        "anuncios": [{"nome": a["nome"], **a["valores"], "ativo": a.get("ativo")} for a in ads],
        "periodo_inteiro": avg,
    }
    if missing:
        notes.append("Sem entrega no periodo (nao mostrados): " + ", ".join(missing) + ".")
    if notes:
        payload["nota"] = " ".join(notes)
    widget = {"type": "anuncios", "metricas": metrics, "anuncios": ads, "media": avg,
              "moeda": total.get("moeda"), "ver_no_manager": link,
              "inicio": start.isoformat(), "fim": stop.isoformat()}
    return payload, widget


async def execute(scope: ChatScope, sb: Any, inp: dict, outcome_cls: Any) -> Any:
    t0 = time.perf_counter()
    summary = {k: inp.get(k) for k in ("anuncios", "inicio", "fim") if inp.get(k) is not None}
    purpose = "montando a ficha do anuncio" if len(inp.get("anuncios") or []) < 2 else "comparando os anuncios"

    def _ms() -> int:
        return int((time.perf_counter() - t0) * 1000)

    if not scope.token:
        return outcome_cls(TOOL_NAME, False, {"error": "Nenhum pack acessivel nesta conversa."}, _ms(), purpose,
                           error="sem escopo", input_summary=summary)
    try:
        payload, widget = await run(scope, sb, inp)
    except (_InputError, RuntimeError) as exc:
        return outcome_cls(TOOL_NAME, False, {"error": str(exc)}, _ms(), purpose, error=str(exc), input_summary=summary)
    return outcome_cls(TOOL_NAME, True, payload, _ms(), purpose, rows=len(payload["anuncios"]),
                       input_summary=summary, widget=widget)
