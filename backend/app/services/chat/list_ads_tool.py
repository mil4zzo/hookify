"""Ferramenta `list_ads` do Chat Analista: uma LISTA de anúncios (pelo nome, a aba
"Por anúncio" do Manager) filtrada pelas regras da tela, desenhada como tabela pela tela e
com o botão "Ver no Manager" levando os mesmos filtros.

O QUE ELA É: um recorte da lista do Manager — cada anúncio com os próprios números no
período. Várias métricas, vários cortes, E/OU e grupos valem. NÃO é: total, média,
comparação entre períodos, métrica que não é coluna da tela (isso é run_query).

DE ONDE VEM A SEMÂNTICA: as regras são a ÁRVORE do motor da tela (campos e operadores do
Manager, porcentagem na escala digitada) e viram SQL por `criteria.compile_criteria` — o
mesmo tradutor do critério de validação, provado contra o avaliador da tela
(supabase/tests/150_criterio_diferencial.py). As métricas saem do dicionário, que a
conferência chat × Manager (parity.py) prova a cada deploy.

SÓ ANÚNCIO COM ENTREGA: `ad_daily` só tem dia com entrega, e a tela lista também o anúncio
ativo zerado. Em vez de fingir que são a mesma lista, os DOIS lados levam o mesmo corte:
aqui `sum(impressions) > 0` e no link a condição "Impressões > 0". "Gasto < 100" sem esse
corte traria centenas de zerados na tela e não aqui.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from app.services.chat import media, sandbox, widgets
from app.services.chat.criteria import EVENT_METRICS, compile_criteria, load_criteria, load_tag_names, metric_specs, _tag_ids
from app.services.chat.lead_economics_tool import _InputError, _periods
from app.services.chat.manager_link import manager_link
from app.services.chat.scope import ChatScope

TOOL_NAME = "list_ads"
DEFAULT_LIMIT = 10
MAX_LIMIT = widgets.MAX_ROWS
MAX_COLUMNS = 6
# Sem `colunas`, a linha mostra o que decide (pedido do idealizador, 05/12): gasto, CPMQL e
# CTR no link. CPMQL só existe com corte de MQL no pack; sem ele, o CPR entra no lugar.
DEFAULT_CHIPS = ["spend", "cpmql", "cpr", "website_ctr"]
DELIVERED = {"type": "condition", "field": "impressions", "operator": ">", "value": "0"}

TOOL_DEFINITION: dict = {
    "name": TOOL_NAME,
    "description": (
        "Lista de anuncios (pelo NOME, como a aba 'Por anuncio' do Manager) filtrada pelas regras da "
        "tela, cada um com os proprios numeros no periodo. A TELA desenha a tabela a partir do "
        "resultado, com o botao 'Ver no Manager' que abre a mesma lista: voce nao redigita as linhas. "
        "Use quando a resposta e uma LISTA de anuncios (top N, 'quais tem hook > 20%', 'gasto abaixo "
        "de 100 ou acima de 200'). Nao serve para total, media, comparacao entre periodos ou metrica "
        "que nao e coluna do Manager (use run_query) nem para margem/CPL (get_lead_economics). So "
        "anuncios com entrega (impressoes) no periodo."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "inicio": {"type": "string", "description": "AAAA-MM-DD (use o periodo da conversa se a pergunta nao der outro)."},
            "fim": {"type": "string", "description": "AAAA-MM-DD, inclusivo."},
            "regras": {
                "type": "object",
                "description": (
                    "Arvore do filtro da tela: {\"logic\": \"AND\"|\"OR\", \"conditions\": [no, ...]}. No = "
                    "{\"type\": \"condition\", \"field\", \"operator\", \"value\"} ou {\"type\": \"group\", "
                    "\"logic\", \"conditions\": [...]}. field = chave de metrica do dicionario (spend, hook, "
                    "ctr, cpr, cpm, results, mqls...) ou ad_name, campaign_name, adset_name, status, tags, "
                    "pack_ids. Metrica: >, >=, <, <=, =, !=, is_empty, is_not_empty, com value em texto na "
                    "escala da tela (hook 20 = 20%; dinheiro na moeda). Nome: contains, not_contains, "
                    "starts_with, equals. status: has_any com [\"ACTIVE\"] ou [\"PAUSED\", "
                    "\"ADSET_PAUSED\", \"CAMPAIGN_PAUSED\"]. Sem filtro: omita."
                ),
            },
            "ordenar_por": {"type": "string", "description": "Chave de metrica do dicionario. Padrao: spend."},
            "ordem": {"type": "string", "enum": ["desc", "asc"]},
            "colunas": {
                "type": "array", "items": {"type": "string"}, "maxItems": MAX_COLUMNS,
                "description": "Metricas mostradas (chaves do dicionario). Padrao: spend, a da ordem e as do filtro.",
            },
            "criterio": {
                "type": "boolean",
                "description": "true em ranking ou julgamento (melhor, pior, top N, quais pausar): junta o criterio de validacao de quem pergunta (regra 3), na lista e no link.",
            },
            "limite": {"type": "integer", "description": f"Linhas na tabela (padrao {DEFAULT_LIMIT}, max {MAX_LIMIT}). O total conta TODAS."},
            "formato": {
                "type": "string", "enum": ["ranking", "barras"],
                "description": "ranking (padrao): numerado, com miniatura. barras: grafico de barras da metrica de `ordenar_por` com a media do periodo marcada — para comparar uma metrica entre poucos anuncios (ate 10).",
            },
        },
        "required": ["inicio", "fim"],
    },
}


def _metric_fields(node: Any) -> list[str]:
    """Campos de métrica citados na árvore, na ordem em que aparecem."""
    out: list[str] = []
    if isinstance(node, dict):
        if node.get("type") == "condition" and node.get("field") in metric_specs():
            out.append(node["field"])
        for c in node.get("conditions") or []:
            out += _metric_fields(c)
    return out


def _metric_key(raw: Any, what: str) -> str:
    key = str(raw or "").strip()
    if key not in metric_specs():
        raise _InputError(f"`{what}` precisa ser uma chave de metrica do dicionario (ex.: spend, hook, ctr, cpr).")
    return key


def _shown(value: Any, ratio: bool) -> Any:
    if value is None:
        return None
    v = float(value)
    if ratio:
        return round(v * 100, 2)
    return int(v) if v.is_integer() else round(v, 2)


def _sql(cols: list[str], order_by: str, descending: bool, having: str, limit: int, has_event: bool) -> str:
    specs = metric_specs()

    def expr(k: str) -> str:
        return "NULL::numeric" if (k in EVENT_METRICS and not has_event) else specs[k].formula

    select = ", ".join(f'({expr(k)}) as "{k}"' for k in cols)
    direction = "desc" if descending else "asc"
    return (
        f"select anuncio as nome, {select},\n"
        "  case when count(distinct moeda) = 1 then min(moeda) end as moeda,\n"
        "  count(*) over () as _total,\n"
        f"  row_number() over (order by ({expr(order_by)}) {direction} nulls last, anuncio) as _pos\n"
        "from ad_daily where dia between $1::date and $2::date\n"
        "group by anuncio\n"
        f"having coalesce(sum(impressions) > 0, false) and ({having})\n"
        f"order by _pos limit {int(limit)}"
    )


_TOP_VARIATION_SQL = """
select distinct on (anuncio) anuncio, ad_id from (
  select anuncio, ad_id, sum(spend) as s from ad_daily
  where dia between $1::date and $2::date and anuncio = any($3::text[])
  group by anuncio, ad_id
) v order by anuncio, s desc nulls last, ad_id"""


async def top_variation(scope: ChatScope, names: list[str], start: Any, stop: Any) -> dict[str, str]:
    """{nome: ad_id da variacao que mais gastou no periodo} — a miniatura e o video do
    anuncio, que e um NOME e pode rodar em varios conjuntos. Falha vira {} (linha sem
    miniatura), nunca derruba a resposta."""
    if not names:
        return {}
    res = await sandbox.run_query(_TOP_VARIATION_SQL, scope.token, [start, stop, names])
    return {str(r["anuncio"]): str(r["ad_id"]) for r in res.rows if r.get("ad_id")} if res.ok else {}


async def period_value(scope: ChatScope, key: str, start: Any, stop: Any, has_event: bool) -> Any:
    """A metrica no periodo inteiro (todos os anuncios da conversa): a "media" do grafico."""
    if key in EVENT_METRICS and not has_event:
        return None
    spec = metric_specs()[key]
    res = await sandbox.run_query(f'select ({spec.formula}) as v from ad_daily where dia between $1::date and $2::date',
                                  scope.token, [start, stop])
    return _shown(res.rows[0].get("v"), spec.ratio) if res.ok and res.rows else None


def column_type(key: str) -> str:
    spec = metric_specs()[key]
    return "percent" if spec.ratio else "money" if spec.money else "number"


def _as_group(tree: dict) -> list[dict]:
    conds = tree.get("conditions")
    return [{"type": "group", "logic": "OR" if tree.get("logic") == "OR" else "AND", "conditions": conds}] if conds else []


async def _with_criteria(scope: ChatScope, sb: Any, having: str, has_event: bool, labels: dict,
                         period: tuple) -> tuple[str, list[dict], str]:
    """O criterio de validacao de quem pergunta, E o filtro. Sem como aplicar (sem criterio,
    campo que o chat nao le, leitura falhou), a lista sai sem ele e a nota diz por que."""
    try:
        tree = await asyncio.to_thread(load_criteria, sb, scope.actor_id)
    except Exception:  # noqa: BLE001 — falha de leitura vira nota, nao derruba a lista
        return having, [], "Nao consegui ler o criterio de validacao: a lista saiu sem ele."
    crit = compile_criteria(tree, has_event=has_event, labels=labels, period=period)
    if crit.status == "ok":
        return f"({crit.sql}) and ({having})", _as_group(tree), f"Criterio de validacao aplicado: {crit.human}."
    if crit.status == "unsupported":
        return having, [], ("O criterio de validacao usa " + ", ".join(crit.unsupported_fields)
                            + ", que o chat nao le: a lista saiu sem ele.")
    return having, [], "Quem pergunta nao tem criterio de validacao: a lista saiu sem corte de amostra."


async def run(scope: ChatScope, sb: Any, inp: dict) -> tuple[dict, dict]:
    """(payload do tool_result, widget). Erro de entrada levanta `_InputError`."""
    periods, notes = _periods({"inicio": inp.get("inicio"), "fim": inp.get("fim")}, scope)
    start, stop = periods[0]
    tree = inp.get("regras") or {}
    if not isinstance(tree, dict):
        raise _InputError("`regras` precisa ser um objeto {logic, conditions}.")
    has_event = scope.action_key is not None
    labels = {p.pack_id: p.name for p in scope.packs}
    tag_ids = _tag_ids(tree)
    if tag_ids:
        labels.update(await asyncio.to_thread(load_tag_names, sb, tag_ids, scope.owners))
    comp = compile_criteria(tree, has_event=has_event, labels=labels, period=(start, stop))
    if comp.status == "unsupported":
        raise _InputError("Estes campos nao dao lista aqui: " + ", ".join(comp.unsupported_fields)
                          + ". Margem e CPL: use get_lead_economics.")
    if comp.status == "none" and tree.get("conditions"):
        raise _InputError("Nenhuma condicao de `regras` e valida (campo fora da lista, valor vazio ou que nao "
                          "vira numero). Confira os campos e operadores na descricao da ferramenta.")

    having, extra = comp.sql or "true", []
    if inp.get("criterio") is True:
        having, extra, crit_note = await _with_criteria(scope, sb, having, has_event, labels, (start, stop))
        notes.append(crit_note)

    order_by = _metric_key(inp.get("ordenar_por") or "spend", "ordenar_por")
    descending = inp.get("ordem") != "asc"
    raw_cols = inp.get("colunas")
    if raw_cols is not None and not isinstance(raw_cols, list):
        raise _InputError("`colunas` precisa ser uma lista de chaves de metrica.")
    asked = [_metric_key(c, "colunas") for c in raw_cols] if raw_cols else []
    filter_fields = _metric_fields(tree)
    # a metrica da ordem vai primeiro: e o numero em destaque de cada linha
    cols = list(dict.fromkeys([order_by, *asked] if asked else [order_by, *DEFAULT_CHIPS, *filter_fields]))
    if asked:
        cols = cols[:MAX_COLUMNS]
    bars = inp.get("formato") == "barras"
    try:
        limit = DEFAULT_LIMIT if inp.get("limite") is None else max(1, min(int(inp["limite"]), MAX_LIMIT))
    except (TypeError, ValueError, OverflowError):
        limit = DEFAULT_LIMIT

    res = await sandbox.run_query(_sql(cols, order_by, descending, having, limit, has_event),
                                  scope.token, [start, stop])
    if not res.ok:
        raise RuntimeError(f"{res.sqlstate}: {res.error}")
    specs = metric_specs()
    rows = sorted(res.rows, key=lambda r: r.get("_pos") or 0)
    total = int(rows[0]["_total"]) if rows else 0
    lines = [{"nome": r.get("nome"), "moeda": r.get("moeda"),
              **{k: _shown(r.get(k), specs[k].ratio) for k in cols}} for r in rows]
    if not asked:
        drop = "cpr" if any(ln.get("cpmql") is not None for ln in lines) else "cpmql"
        if drop != order_by and drop not in filter_fields:
            cols.remove(drop)
            for ln in lines:
                ln.pop(drop, None)
        cols = cols[:MAX_COLUMNS]
    columns = [(k, specs[k].label, column_type(k)) for k in cols]
    ids = await top_variation(scope, [str(ln["nome"]) for ln in lines], start, stop)
    thumbs = await media.thumbnails(sb, scope.owners, list(ids.values()))
    for ln in lines:
        ad_id = ids.get(str(ln["nome"]))
        if ad_id:
            ln["ad_id"] = ad_id
            if thumbs.get(ad_id):
                ln["thumb"] = thumbs[ad_id]
    average = await period_value(scope, order_by, start, stop, has_event) if bars else None

    # Os dois lados com o mesmo corte de entrega (ver o cabeçalho).
    link_tree = {"logic": "AND", "conditions": [DELIVERED, *extra, *_as_group(tree)]}
    link = manager_link(scope, start, stop, tab="por-anuncio", rules=link_tree)

    payload: dict[str, Any] = {
        "inicio": start.isoformat(), "fim": stop.isoformat(),
        "total": total, "mostrados": len(lines),
        "filtro": comp.human or "sem filtro (todos os anuncios com entrega)",
        "ordem": f"{order_by} {'desc' if descending else 'asc'}",
        "colunas": {k: f"{label} ({'%' if t == 'percent' else 'moeda' if t == 'money' else 'numero'})"
                    for k, label, t in columns},
        "linhas": [{k: v for k, v in ln.items() if k not in ("ad_id", "thumb")} for ln in lines],
    }
    if bars:
        payload["media_do_periodo"] = average
    if notes:
        payload["nota"] = " ".join(notes)
    widget = widgets.ad_list(columns, lines, total, link, destaque=order_by,
                             formato="barras" if bars else None, media=average)
    widget.update(inicio=start.isoformat(), fim=stop.isoformat())   # a tela abre o anúncio neste período
    return payload, widget


async def execute(scope: ChatScope, sb: Any, inp: dict, outcome_cls: Any) -> Any:
    t0 = time.perf_counter()
    summary = {k: inp.get(k) for k in ("inicio", "fim", "regras", "criterio", "ordenar_por", "ordem", "colunas", "limite", "formato")
               if inp.get(k) is not None}
    purpose = "listando os anuncios do filtro"

    def _ms() -> int:
        return int((time.perf_counter() - t0) * 1000)

    if not scope.token:
        return outcome_cls(TOOL_NAME, False, {"error": "Nenhum pack acessivel nesta conversa."}, _ms(), purpose,
                           error="sem escopo", input_summary=summary)
    try:
        payload, widget = await run(scope, sb, inp)
    except (_InputError, RuntimeError) as exc:
        return outcome_cls(TOOL_NAME, False, {"error": str(exc)}, _ms(), purpose, error=str(exc), input_summary=summary)
    return outcome_cls(TOOL_NAME, True, payload, _ms(), purpose, rows=len(payload["linhas"]),
                       input_summary=summary, widget=widget)

