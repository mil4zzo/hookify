"""Ferramenta `chart_series` do Chat Analista: métricas DIA A DIA, desenhadas pela tela.

- linha (1 métrica): a curva por dia com o valor do período inteiro tracejado — "o CPR
  subiu?", "como evoluiu o hook?".
- painel (2 ou 3 métricas): cada uma com o total do período, a variação contra o período
  anterior de mesmo tamanho e as barrinhas por dia — "como foi a semana?".

Uma consulta só: `grouping sets ((dia), (dia >= inicio))` dá os dias e os dois totais
(período e anterior). Total é a fórmula do dicionário sobre o período, nunca média de dias.
O gráfico de barras por anúncio é a list_ads com formato 'barras'.
"""
from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

from app.services.chat import sandbox
from app.services.chat.criteria import EVENT_METRICS, metric_specs
from app.services.chat.lead_economics_tool import _InputError, _periods
from app.services.chat.list_ads_tool import _metric_key, _shown, column_type
from app.services.chat.manager_link import manager_link
from app.services.chat.scope import ChatScope
from app.services.chat.widgets import better

TOOL_NAME = "chart_series"
MAX_METRICS = 3
MAX_ADS = 10
MAX_DAYS = 120

TOOL_DEFINITION: dict = {
    "name": TOOL_NAME,
    "description": (
        "Grafico de metricas por DIA, desenhado pela TELA. 1 metrica: linha com o valor do periodo "
        "tracejado ('o CPR subiu?', 'como evoluiu'). 2 ou 3: painel com o total, a variacao contra o "
        "periodo anterior de mesmo tamanho e barrinhas por dia ('como foi a semana?'). Todos os anuncios "
        f"da conversa, ou so os de `anuncios`. Ate {MAX_DAYS} dias. Voce recebe os numeros para comentar."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "metricas": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": MAX_METRICS,
                         "description": "Chaves do dicionario (spend, cpr, cpmql, hook, website_ctr...)."},
            "inicio": {"type": "string", "description": "AAAA-MM-DD (o periodo da conversa se a pergunta nao der outro)."},
            "fim": {"type": "string", "description": "AAAA-MM-DD, inclusivo."},
            "anuncios": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_ADS,
                         "description": "Nomes exatos para restringir; omita para a conversa inteira."},
        },
        "required": ["metricas", "inicio", "fim"],
    },
}


def _sql(keys: list[str], has_event: bool, by_name: bool) -> str:
    specs = metric_specs()
    cols = ", ".join(f'({"NULL::numeric" if k in EVENT_METRICS and not has_event else specs[k].formula}) as "{k}"'
                     for k in keys)
    names = " and anuncio = any($4::text[])" if by_name else ""
    return (
        f"select dia, (dia >= $1::date) as atual, grouping(dia) as _total, {cols},\n"
        "  case when count(distinct moeda) = 1 then min(moeda) end as moeda\n"
        f"from ad_daily where dia between $3::date and $2::date{names}\n"
        "group by grouping sets ((dia), ((dia >= $1::date)))"
    )


async def run(scope: ChatScope, inp: dict) -> tuple[dict, dict]:
    periods, notes = _periods({"inicio": inp.get("inicio"), "fim": inp.get("fim")}, scope)
    start, stop = periods[0]
    days = (stop - start).days + 1
    if days > MAX_DAYS:
        raise _InputError(f"Periodo de {days} dias: o grafico vai ate {MAX_DAYS}. Encurte o periodo.")
    raw = inp.get("metricas")
    keys = list(dict.fromkeys(_metric_key(k, "metricas") for k in (raw if isinstance(raw, list) else [raw]) if k))
    if not keys:
        raise _InputError("Informe `metricas`: de 1 a 3 chaves do dicionario.")
    keys = keys[:MAX_METRICS]
    raw_names = inp.get("anuncios")
    names = [str(n).strip() for n in (raw_names if isinstance(raw_names, list) else []) if str(n or "").strip()][:MAX_ADS]
    has_event = scope.action_key is not None
    prev_start = start - timedelta(days=days)
    params: list[Any] = [start, stop, prev_start] + ([names] if names else [])
    res = await sandbox.run_query(_sql(keys, has_event, bool(names)), scope.token, params)
    if not res.ok:
        raise RuntimeError(f"{res.sqlstate}: {res.error}")
    specs = metric_specs()

    def vals(r: dict) -> dict:
        return {k: _shown(r.get(k), specs[k].ratio) for k in keys}

    points = sorted(({"dia": str(r["dia"]), **vals(r)} for r in res.rows
                     if r.get("_total") == 0 and r.get("dia") and str(r["dia"]) >= start.isoformat()),
                    key=lambda p: p["dia"])
    totals = {bool(r.get("atual")): r for r in res.rows if r.get("_total") == 1}
    current, previous = vals(totals.get(True, {})), vals(totals.get(False, {}))
    if not points:
        raise _InputError("Nenhum dia com entrega nesse periodo" + (" para esses anuncios." if names else "."))
    metrics = [{"campo": k, "rotulo": specs[k].label, "tipo": column_type(k), "melhor": better(k)} for k in keys]
    rules = ({"logic": "OR", "conditions": [{"type": "condition", "field": "ad_name", "operator": "equals", "value": n}
                                            for n in names]} if names else None)
    widget: dict[str, Any] = {
        "type": "serie", "formato": "linha" if len(keys) == 1 else "painel", "metricas": metrics,
        "pontos": points, "periodo": current, "anterior": previous,
        "moeda": (totals.get(True) or {}).get("moeda"), "inicio": start.isoformat(), "fim": stop.isoformat(),
        "ver_no_manager": manager_link(scope, start, stop, tab="por-anuncio", rules=rules),
    }
    if names:
        widget["anuncios"] = names
    payload: dict[str, Any] = {
        "inicio": start.isoformat(), "fim": stop.isoformat(),
        "anterior": {"inicio": prev_start.isoformat(), "fim": (start - timedelta(days=1)).isoformat(), **previous},
        "periodo_inteiro": current, "por_dia": points,
    }
    if notes:
        payload["nota"] = " ".join(notes)
    return payload, widget


async def execute(scope: ChatScope, sb: Any, inp: dict, outcome_cls: Any) -> Any:
    t0 = time.perf_counter()
    summary = {k: inp.get(k) for k in ("metricas", "inicio", "fim", "anuncios") if inp.get(k) is not None}
    purpose = "montando o grafico por dia"

    def _ms() -> int:
        return int((time.perf_counter() - t0) * 1000)

    if not scope.token:
        return outcome_cls(TOOL_NAME, False, {"error": "Nenhum pack acessivel nesta conversa."}, _ms(), purpose,
                           error="sem escopo", input_summary=summary)
    try:
        payload, widget = await run(scope, inp)
    except (_InputError, RuntimeError) as exc:
        return outcome_cls(TOOL_NAME, False, {"error": str(exc)}, _ms(), purpose, error=str(exc), input_summary=summary)
    return outcome_cls(TOOL_NAME, True, payload, _ms(), purpose, rows=len(payload["por_dia"]),
                       input_summary=summary, widget=widget)
