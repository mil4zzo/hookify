"""Ferramenta `daily_series` do Chat Analista: anúncio a anúncio, dia a dia, só as métricas pedidas.

Também por conjunto, campanha, pack ou total, e por semana (`nivel`, `granularidade`): em
10/12 a análise do CPL Max montou campanha x dia à mão em SQL, paginando "ranks 1 a 30", e
foram essas consultas que estouraram o tempo. Aqui cada semana é uma consulta só.

Para ver o que acontece com um anúncio quando ele escala ou morre: o gasto do dia ao lado do
CPM, do CTR, do connect rate, da conversão de página — e, se pedidos, de leads com nota,
CPL Max, CPL Real e margem do dia. Quem escolhe os anúncios e as métricas é o modelo.

DE ONDE VEM CADA PARTE
- Métricas do dicionário: `ad_daily` agrupada por (anúncio, dia), a mesma fórmula do
  dicionário que a conferência chat × Manager (parity.py) prova.
- Economia do lead (só se pedida): a função do Manager (`get_lead_economics`) com UM CORTE
  POR DIA no `p_lead_period_starts` — o mecanismo das vigências: cada dia vira um trecho do
  histograma de notas, e a conta põe cada trecho na vigência que o contém. A conta de cada
  dia é a da tela sobre aquele dia só, com o gasto do dia. Conferido no EI.32 (22 anúncios,
  28 dias): somando os dias, gasto e leads com nota batem com o período inteiro.
- Uma consulta por semana: o EI.32 inteiro (28 dias, 12 packs) numa só estourou os 8 s com o
  disco frio; o corte por dia em si não pesa (3,3 s quente, igual ao corte por vigência).
"""
from __future__ import annotations

import asyncio
import time
from datetime import date, timedelta
from typing import Any, Optional

from app.core import config
from app.services import lead_economics as le
from app.services.chat import lead_economics_tool as let
from app.services.chat import sandbox
from app.services.chat.criteria import EVENT_METRICS, metric_specs
from app.services.chat.lead_economics_tool import _InputError, _periods
from app.services.chat.list_ads_tool import _shown
from app.services.chat.sandbox import cap_rows
from app.services.chat.scope import ChatScope

TOOL_NAME = "daily_series"
DAY_CHUNK = 7
MAX_DAYS = let.MAX_CALLS * DAY_CHUNK      # 84
MAX_ADS = 25
MAX_METRICS = 8
DEFAULT_ADS = 10
# Economia do lead: nome na entrada -> campo de `lead_economics_tool._metrics`.
LEAD_METRICS = {"leads_com_nota": "leads_com_nota", "cpl_max": "cpl_max", "cpl_real": "cpl_real", "margem": "margem_pct"}
# Nível -> chave da linha em ad_daily. Conjunto e campanha saem por id (o nome mora em `ads`).
LEVELS = {"anuncio": "anuncio", "conjunto": "adset_id", "campanha": "campaign_id", "pack": "pack", "total": "'total'::text"}
_NAMES_SQL = {
    "conjunto": "select adset_id as k, max(conjunto) as nome from ads where adset_id = any($1::text[]) group by 1",
    "campanha": "select campaign_id as k, max(campanha) as nome from ads where campaign_id = any($1::text[]) group by 1",
}

TOOL_DEFINITION: dict = {
    "name": TOOL_NAME,
    "description": (
        "Serie DIA A DIA (ou por semana) por anuncio, conjunto, campanha, pack ou total, so com as metricas "
        "pedidas: chaves do dicionario (spend, cpm, "
        "website_ctr, connect_rate, page_conv, cpr, cpmql...) e, da economia do lead, leads_com_nota, "
        "cpl_max, cpl_real e margem (os numeros do Manager, calculados sobre cada dia). Use para ver como um "
        "anuncio se comporta quando escala ou cai. Voce escolhe os anuncios: `anuncios` (nomes exatos) ou os "
        "de maior gasto no periodo (com `anuncio_contem` para recortar), paginando com `pular`. Cada metrica "
        "vem numa lista com uma posicao por dia de `dias` (null = sem entrega ou sem conta naquele dia). Dia "
        "com menos de 20 leads com nota da CPL Max e margem instaveis. Com metricas da economia do lead, a "
        "resposta traz as `vigencias`: nessas datas o cadastro do pack muda e o CPL Max muda junto. Use esta "
        "ferramenta em vez de montar campanha x dia em SQL: ela ja pagina e divide o periodo em semanas."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "metricas": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": MAX_METRICS,
                         "description": "Chaves do dicionario e/ou leads_com_nota, cpl_max, cpl_real, margem."},
            "inicio": {"type": "string", "description": "AAAA-MM-DD."},
            "fim": {"type": "string", "description": f"AAAA-MM-DD, inclusivo. Ate {MAX_DAYS} dias."},
            "anuncios": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_ADS,
                         "description": "Nomes exatos, nessa ordem. Omita para os de maior gasto."},
            "anuncio_contem": {"type": "string", "description": "Sem `anuncios`: so anuncios cujo nome contem isto (sem caixa)."},
            "limite": {"type": "integer", "description": f"Anuncios por pagina (padrao {DEFAULT_ADS}, max {MAX_ADS})."},
            "pular": {"type": "integer", "description": "Sem `anuncios`: pula os N de maior gasto (o aviso_serie diz o proximo valor)."},
            "nivel": {"type": "string", "enum": list(LEVELS),
                      "description": "Uma linha por anuncio (padrao), conjunto, campanha, pack ou o total. `anuncio_contem` "
                                     "recorta os anuncios somados em qualquer nivel. Economia do lead so por anuncio."},
            "granularidade": {"type": "string", "enum": ["dia", "semana"],
                              "description": "dia (padrao) ou semana: blocos de 7 dias a partir de `inicio`. Economia do lead so por dia."},
        },
        "required": ["metricas", "inicio", "fim"],
    },
}

# Os de maior gasto no período, como a lista do Manager (só quem teve entrega).
_TOP_SQL = """
select {key} as k, count(*) over () as _total from ad_daily
where dia between $1::date and $2::date and ($3::text is null or strpos(lower(anuncio), lower($3::text)) > 0)
group by 1 having coalesce(sum(impressions) > 0, false)
order by sum(spend) desc nulls last, 1 limit $4 offset $5"""


def _keys(inp: dict) -> tuple[list[str], list[str]]:
    raw = inp.get("metricas")
    raw = raw if isinstance(raw, list) else [raw] if raw else []
    keys = list(dict.fromkeys(str(k or "").strip() for k in raw if str(k or "").strip()))
    specs = metric_specs()
    bad = [k for k in keys if k not in specs and k not in LEAD_METRICS]
    if bad or not keys:
        raise _InputError("`metricas`: de 1 a 8 chaves do dicionario (spend, cpm, website_ctr...) ou leads_com_nota, "
                          f"cpl_max, cpl_real, margem.{' Desconhecidas: ' + ', '.join(bad) if bad else ''}")
    if len(keys) > MAX_METRICS:
        raise _InputError(f"No maximo {MAX_METRICS} metricas por chamada.")
    return [k for k in keys if k in specs], [k for k in keys if k in LEAD_METRICS]


def _int(inp: dict, key: str, default: int) -> int:
    try:
        return default if inp.get(key) is None else int(inp[key])
    except (TypeError, ValueError, OverflowError):
        raise _InputError(f"`{key}` precisa ser um inteiro.") from None


async def _query(sql: str, token: str, params: list, **caps: int) -> Any:
    res = await sandbox.run_query(sql, token, params, **caps)
    if res.sqlstate == "57014":
        # Disco frio: a 1ª leitura do período paga o disco (EI.31, 7 packs: 7,5 s de 10; a mesma
        # consulta quente, 0,4 s) e deixa as páginas na memória. Uma segunda tentativa só.
        res = await sandbox.run_query(sql, token, params, **caps)
    if not res.ok:
        raise RuntimeError(f"{res.sqlstate}: {res.error}")
    return res


async def _lead_by_day(scope: ChatScope, sb: Any, chunks: list[list[date]], names: list[str], contains: Optional[str],
                       spend: dict[tuple[int, str], Any]) -> tuple[dict[tuple[int, str], dict], dict, list[str], bool]:
    """{(posição, dia): métricas da economia do lead}, motivos sem conta, vigências, se cortou."""
    by_pack = await asyncio.to_thread(let._load_by_pack, sb, scope)
    vig = let._period_cuts(by_pack)
    if not any(by_pack.values()):
        return {}, {n: "pack_sem_cadastro" for n in names}, vig, False
    pos = {n: i for i, n in enumerate(names)}
    out: dict[tuple[int, str], dict] = {}
    reasons: dict[str, str] = {}
    truncated = False
    for ch in chunks:
        cuts = sorted(set(vig) | {d.isoformat() for d in ch})
        rows, more = await asyncio.to_thread(
            let._fetch_rows, sb, scope, start=ch[0], stop=ch[-1], group_by="ad_name",
            pack_ids=[p.pack_id for p in scope.packs], filters={"anuncio_contem": contains}, cuts=cuts)
        truncated = truncated or more
        for r in rows:
            i = pos.get(str(r.get("ad_name") or r.get("group_key")))
            if i is None:
                continue
            cfg, why = le.resolve_row_lead_economics(r.get("pack_ids"), by_pack)
            if not cfg:
                reasons[names[i]] = let._REASONS[why]
                continue
            split = r.get("leadscore_by_period") or {}
            for key, h in (split.get("histograms") or {}).items():
                if int(key) == 0:
                    continue  # antes do 1º corte: fora do pedaço (todo dia do pedaço é um corte)
                day = split["cuts"][int(key) - 1]
                m = le.compute_lead_economics(le.row_spend(spend.get((i, day))), h,
                                              {"cuts": split["cuts"], "histograms": {key: h}}, cfg)
                if m is not None and m["leads_scored"]:
                    out[(i, day)] = let._metrics(m)
    return out, reasons, vig, truncated


async def run(scope: ChatScope, sb: Any, inp: dict) -> dict:
    keys, lead_keys = _keys(inp)
    level = str(inp.get("nivel") or "anuncio").strip()
    grain = str(inp.get("granularidade") or "dia").strip()
    if level not in LEVELS:
        raise _InputError("`nivel` precisa ser anuncio, conjunto, campanha, pack ou total.")
    if grain not in ("dia", "semana"):
        raise _InputError("`granularidade` precisa ser dia ou semana.")
    weekly = grain == "semana"
    if lead_keys and (level != "anuncio" or weekly):
        raise _InputError("Economia do lead (leads_com_nota, cpl_max, cpl_real, margem) so por anuncio e por dia. "
                          "Por conjunto/campanha/pack ou por semana, use get_lead_economics com `periodos`.")
    key_sql = LEVELS[level]
    periods, notes = _periods({"inicio": inp.get("inicio"), "fim": inp.get("fim")}, scope)
    start, stop = periods[0]
    n_days = (stop - start).days + 1
    if n_days > MAX_DAYS:
        raise _InputError(f"Periodo de {n_days} dias: vai ate {MAX_DAYS}. Encurte o periodo.")
    limit = max(1, min(_int(inp, "limite", DEFAULT_ADS), MAX_ADS))
    skip = max(0, _int(inp, "pular", 0))
    contains = str(inp.get("anuncio_contem") or "").strip() or None
    raw_names = inp.get("anuncios")
    wanted = list(dict.fromkeys(str(n).strip() for n in (raw_names if isinstance(raw_names, list) else [raw_names] if raw_names else [])
                                if str(n or "").strip()))[:MAX_ADS]
    if wanted and level != "anuncio":
        raise _InputError("`anuncios` so vale com nivel anuncio. Nos outros niveis as linhas saem pelo gasto (use `pular`).")

    if wanted:
        names, total = wanted, len(wanted)
    else:
        res = await _query(_TOP_SQL.format(key=key_sql), scope.token, [start, stop, contains, limit, skip])
        names = [str(r["k"]) for r in res.rows]
        total = int(res.rows[0]["_total"]) if res.rows else 0

    days = [start + timedelta(days=i) for i in range(n_days)]
    chunks = [days[i:i + DAY_CHUNK] for i in range(0, n_days, DAY_CHUNK)]
    specs, has_event = metric_specs(), scope.action_key is not None
    cols = "".join(f', ({"NULL::numeric" if k in EVENT_METRICS and not has_event else specs[k].formula}) as "{k}"' for k in keys)
    # A linha leva a posição do nome, não o nome (nome de anúncio tem 60+ caracteres).
    # Por semana, cada pedaço (7 dias a partir de `inicio`) é uma semana: o rótulo é o 1º dia dele.
    sql = (f"select array_position($3::text[], {key_sql}) as i, {'$1::date' if weekly else 'dia'} as dia, "
           f"sum(spend) as _gasto{cols}\nfrom ad_daily where dia between $1::date and $2::date and {key_sql} = any($3::text[])"
           "\n and ($4::text is null or strpos(lower(anuncio), lower($4::text)) > 0)"
           f"\ngroup by 1{'' if weekly else ', dia'}")
    vals: dict[tuple[int, str], dict] = {}
    for ch in (chunks if names else []):
        res = await _query(sql, scope.token, [ch[0], ch[-1], names, None if wanted else contains])
        if res.truncated:
            raise _InputError("Resposta do banco grande demais: peca menos anuncios ou menos metricas.")
        for r in res.rows:
            vals[(int(r["i"]) - 1, str(r["dia"])[:10])] = r

    lead: dict[tuple[int, str], dict] = {}
    reasons: dict[str, str] = {}
    vig: list[str] = []
    truncated = False
    if lead_keys and names:
        lead, reasons, vig, truncated = await _lead_by_day(
            scope, sb, chunks, names, None if wanted else contains, {k: v.get("_gasto") for k, v in vals.items()})

    iso = [ch[0].isoformat() for ch in chunks] if weekly else [d.isoformat() for d in days]
    labels: dict[str, Any] = {}
    if level in _NAMES_SQL and names:
        labels = {str(r["k"]): r["nome"] for r in (await _query(_NAMES_SQL[level], scope.token, [names])).rows}
    out = []
    for i, name in enumerate(names):
        row: dict[str, Any] = {"id": name, "nome": labels.get(name)} if level in _NAMES_SQL else {"nome": name}
        for k in keys:
            row[k] = [_shown((vals.get((i, d)) or {}).get(k), specs[k].ratio) for d in iso]
        for k in lead_keys:
            row[k] = [(lead.get((i, d)) or {}).get(LEAD_METRICS[k]) for d in iso]
        out.append(row)
    lines, _ = cap_rows(out, len(out), config.CHAT_SANDBOX_MAX_BYTES)

    payload: dict[str, Any] = {"inicio": start.isoformat(), "fim": stop.isoformat(), "nivel": level,
                               ("semanas" if weekly else "dias"): iso, "serie": lines}
    if weekly and n_days % DAY_CHUNK:
        payload["aviso_semana"] = f"A ultima semana ({iso[-1]}) tem so {n_days % DAY_CHUNK} dia(s): compare somas com cuidado."
    pct = [k for k in keys if specs[k].ratio] + (["margem"] if "margem" in lead_keys else [])
    if pct:
        payload["em_pct"] = pct
    if wanted:
        missing = [n for i, n in enumerate(names) if not any((i, d) in vals for d in iso)]
        if missing:
            payload["sem_entrega_no_periodo"] = missing
        if len(lines) < len(names):
            payload["aviso_serie"] = (f"Resposta grande demais: mostrei {len(lines)} de {len(names)}. "
                                      "Peca menos anuncios ou menos metricas.")
    else:
        payload.update({"serie_total": total, "serie_de": skip + 1 if lines else 0})
        if skip + len(lines) < total:
            payload["aviso_serie"] = (f"Mostrei {len(lines)} de {total} (posicoes {skip + 1} a {skip + len(lines)} pelo "
                                      f"gasto do periodo). Para os proximos, repita com pular={skip + len(lines)}.")
    if lead_keys:
        inside = [v for v in vig if start.isoformat() < v <= stop.isoformat()]
        if inside:
            payload["vigencias"] = inside
            payload["aviso_vigencias"] = ("Nessas datas o cadastro da economia do lead muda (conversao por nota, produto "
                                          "ou meta): o CPL Max e a margem mudam por causa do cadastro, sem o anuncio "
                                          "mudar. Compare dias dentro da mesma vigencia; o detalhe esta em "
                                          "get_judgment_criteria.")
        if reasons:
            payload["sem_conta"] = [{"nome": n, "motivo": m} for n, m in reasons.items()]
        if truncated:
            payload["aviso"] = f"Mais de {let.MAX_ROWS} anuncios numa semana: a economia do lead cobre so os de maior gasto."
    if notes:
        payload["nota"] = " ".join(notes)
    return payload


async def execute(scope: ChatScope, sb: Any, inp: dict, outcome_cls: Any) -> Any:
    t0 = time.perf_counter()
    summary = {k: inp.get(k) for k in ("metricas", "inicio", "fim", "anuncios", "anuncio_contem", "limite", "pular",
                                       "nivel", "granularidade")
               if inp.get(k) is not None}
    purpose = "montando a serie por dia"

    def _ms() -> int:
        return int((time.perf_counter() - t0) * 1000)

    if not scope.token:
        return outcome_cls(TOOL_NAME, False, {"error": "Nenhum pack acessivel nesta conversa."}, _ms(), purpose,
                           error="sem escopo", input_summary=summary)
    try:
        payload = await run(scope, sb, inp)
    except (_InputError, RuntimeError) as exc:
        return outcome_cls(TOOL_NAME, False, {"error": str(exc)}, _ms(), purpose, error=str(exc), input_summary=summary)
    except Exception as exc:  # noqa: BLE001 — só o teto do banco vira conselho; o resto segue para o handler geral
        if getattr(exc, "code", None) != "57014":
            raise
        msg = "A consulta passou do tempo limite do banco. Encurte o periodo ou peca menos anuncios."
        return outcome_cls(TOOL_NAME, False, {"error": msg}, _ms(), purpose, error="57014", input_summary=summary)
    return outcome_cls(TOOL_NAME, True, payload, _ms(), purpose, rows=len(payload["serie"]), input_summary=summary)
