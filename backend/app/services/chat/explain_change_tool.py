"""Ferramenta `explain_change` do Chat Analista: por que o custo por resultado mudou entre dois períodos.

A conta é a do painel "O que mudou?" da tela (`frontend/lib/metrics/diagnostics.ts`), portada
linha a linha e presa a ela por uma fixture gerada pelo próprio TS
(`frontend/scripts/generate-diagnostics-fixture.ts`, teste `tests/test_chat_explain_change.py`):

- Identidade: CPR = (CPM/1000) / (CTR de link x connect rate x conversão de página), e
  CPMQL = CPR / taxa de MQL (MQL/resultado). Cada fator é soma sobre soma do recorte.
- LMDI-I: a variação do custo se divide entre os fatores, `L(B, A) x sinal x ln(fator_B/fator_A)`,
  com L a média logarítmica. Fecha exato (sem termo de interação); só sobra resíduo quando um
  fator não tem conta num dos períodos (ex.: formulário instantâneo, sem LPV).
- Shift-share simétrico (mistura centrada na média): a parte de cada fator se divide entre as
  linhas (anúncio, conjunto, campanha ou pack) em "por desempenho" (a taxa da linha mudou) e
  "por mistura" (a verba/volume migrou para uma linha melhor ou pior que a média).

Dados: `ad_daily` pelo sandbox, uma consulta por semana de cada período (gasto, impressões,
cliques no link, LPV, resultados e MQL por chave, só quem teve entrega), somadas aqui. A conta é
toda aqui, nada no modelo.
"""
from __future__ import annotations

import math
import time
from datetime import date, timedelta
from typing import Any, Optional

from app.services.chat.daily_series_tool import _NAMES_SQL, DAY_CHUNK, _query
from app.services.chat.lead_economics_tool import _InputError, _periods
from app.services.chat.scope import ChatScope

TOOL_NAME = "explain_change"
MIN_IMPRESSIONS = 500   # os mesmos guardas de volume da tela
MIN_RESULTS = 3
MAX_KEYS = 5000         # linhas (chaves) por consulta; a conta precisa de todas
MAX_DAYS = 35           # por período: até 5 consultas de uma semana cada
MAX_BYTES = 3_000_000
DEFAULT_TOP = 5
MAX_TOP = 15
LEVELS = {"anuncio": "anuncio", "conjunto": "adset_id", "campanha": "campaign_id", "pack": "pack"}
LABELS = {"cpm": "CPM", "website_ctr": "CTR de link", "connect_rate": "Connect rate",
          "page_conv": "Conversao da pagina", "mql_rate": "Taxa de MQL (MQL/resultado)"}
_RATIO = {"website_ctr", "connect_rate", "page_conv", "mql_rate"}
_FIELDS = ("spend", "impressions", "inline", "lpv", "results", "mqls")

TOOL_DEFINITION: dict = {
    "name": TOOL_NAME,
    "description": (
        "Por que o custo por resultado (CPR, ou CPMQL) mudou do periodo A para o B. Devolve o custo de cada "
        "periodo, a variacao e quanto dela veio de cada fator do funil (CPM, CTR de link, connect rate, "
        "conversao da pagina e, no CPMQL, taxa de MQL), em moeda e em % da variacao, somando exatamente a "
        "variacao (decomposicao LMDI, a mesma do painel 'O que mudou?' do Hookify). Separa o que veio da "
        "piora/melhora das proprias linhas ('por_desempenho') do que veio da verba migrando entre elas "
        "('por_mistura') e lista as linhas que mais pesaram. Numeros prontos: nao recalcule. Use para "
        "'por que o CPR/CPL subiu (ou caiu)', 'o que mudou de uma semana para outra'."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "periodo_a": {"type": "object", "description": "O periodo de referencia (o 'antes'): {inicio, fim} em AAAA-MM-DD.",
                          "properties": {"inicio": {"type": "string"}, "fim": {"type": "string"}}},
            "periodo_b": {"type": "object", "description": "O periodo comparado (o 'depois'): {inicio, fim} em AAAA-MM-DD.",
                          "properties": {"inicio": {"type": "string"}, "fim": {"type": "string"}}},
            "alvo": {"type": "string", "enum": ["cpr", "cpmql"], "description": "cpr (padrao) ou cpmql."},
            "nivel": {"type": "string", "enum": list(LEVELS),
                      "description": "Linhas da mistura e do top: anuncio (padrao), conjunto, campanha ou pack."},
            "anuncio_contem": {"type": "string", "description": "So anuncios cujo nome contem isto (sem caixa)."},
            "top": {"type": "integer", "description": f"Quantas linhas no top (padrao {DEFAULT_TOP}, max {MAX_TOP})."},
        },
        "required": ["periodo_a", "periodo_b"],
    },
}


# ─── A conta (espelho de diagnostics.ts) ─────────────────────────────────────

def log_mean(a: float, b: float) -> float:
    """L(a,b) = (a-b)/(ln a - ln b); L(a,a) = a; L(<=0,_) = 0."""
    if a <= 0 or b <= 0 or not math.isfinite(a) or not math.isfinite(b):
        return 0.0
    if abs(a - b) < 1e-12:
        return a
    return (a - b) / (math.log(a) - math.log(b))


def _rate(c: dict, driver: str) -> Optional[float]:
    """Taxa de um fator sobre contagens (de uma linha ou do recorte); None = sem denominador."""
    if driver == "cpm":
        return c["spend"] * 1000 / c["impressions"] if c["impressions"] > 0 else None
    if driver == "website_ctr":
        return c["inline"] / c["impressions"] if c["impressions"] > 0 else None
    if driver == "connect_rate":
        return c["lpv"] / c["inline"] if c["inline"] > 0 else None
    if driver == "page_conv":
        return c["results"] / c["lpv"] if c["lpv"] > 0 else None
    return c["mqls"] / c["results"] if c["results"] > 0 and c["mqls"] is not None else None


def _denom(c: dict, driver: str) -> float:
    return {"cpm": c["impressions"], "website_ctr": c["impressions"], "connect_rate": c["inline"],
            "page_conv": c["lpv"], "mql_rate": c["results"]}[driver]


def _sum(rows: list[dict], side: str) -> dict:
    acc = dict.fromkeys(_FIELDS, 0.0)
    for r in rows:
        for f in _FIELDS:
            acc[f] += r[side][f] or 0
    return acc


def _target_value(c: dict, target: str) -> Optional[float]:
    if target == "cpmql":
        return c["spend"] / c["mqls"] if c["mqls"] > 0 else None
    return c["spend"] / c["results"] if c["results"] > 0 else None


def decompose(rows: list[dict], target: str, min_impressions: int = MIN_IMPRESSIONS,
              min_results: int = MIN_RESULTS) -> dict:
    """`decomposePack`: rows = [{key, prev: contagens, last: contagens}]."""
    cp, cl = _sum(rows, "prev"), _sum(rows, "last")
    tp, tl = _target_value(cp, target), _target_value(cl, target)
    keys = ["cpm", "website_ctr", "connect_rate", "page_conv"] + (["mql_rate"] if target == "cpmql" else [])
    min_ok = (cl["impressions"] >= min_impressions and cl["results"] >= min_results
              and cp["impressions"] >= min_impressions and cp["results"] >= min_results)
    out = {"target": target, "target_prev": tp, "target_last": tl, "min_volume_ok": min_ok, "counts": (cp, cl)}
    if tp is None or tl is None or not math.isfinite(tp) or not math.isfinite(tl):
        out.update(delta=None, residual=0.0,
                   drivers=[{"driver": k, "contribution": None, "status": "collapsed", "rate_prev": None, "rate_last": None}
                            for k in keys])
        return out
    delta = tl - tp
    weight = log_mean(tl, tp)
    drivers, sum_ok = [], 0.0
    for k in keys:
        rp, rl = _rate(cp, k), _rate(cl, k)
        if rp is None or rl is None or rp <= 0 or rl <= 0 or not math.isfinite(rp) or not math.isfinite(rl):
            status = "collapsed" if rp is None and rl is None else "undefined"
            drivers.append({"driver": k, "contribution": None, "status": status, "rate_prev": rp, "rate_last": rl})
            continue
        sign = 1 if k == "cpm" else -1  # CPM encarece; taxa do funil maior barateia
        c = weight * sign * math.log(rl / rp)
        drivers.append({"driver": k, "contribution": c, "status": "ok", "rate_prev": rp, "rate_last": rl})
        sum_ok += c
    out.update(delta=delta, residual=delta - sum_ok, drivers=drivers)
    return out


def attribute(rows: list[dict], dec: dict) -> list[dict]:
    """`attributeAllDriversToAds`: por linha, o total (desempenho + mistura) e a parte de cada fator."""
    sp_prev = sum(r["prev"]["spend"] for r in rows)
    sp_last = sum(r["last"]["spend"] for r in rows)
    acc = {r["key"]: {"rate": 0.0, "mix": 0.0, "per": {}, "mix_per": {}} for r in rows}
    for d in dec["drivers"]:
        if d["status"] != "ok" or d["contribution"] is None:
            continue
        k, ck = d["driver"], d["contribution"]
        dp_tot = sum(_denom(r["prev"], k) for r in rows)
        dl_tot = sum(_denom(r["last"], k) for r in rows)
        pr_prev = sum(_denom(r["prev"], k) * (_rate(r["prev"], k) or 0) for r in rows) / dp_tot if dp_tot > 0 else None
        pr_last = sum(_denom(r["last"], k) * (_rate(r["last"], k) or 0) for r in rows) / dl_tot if dl_tot > 0 else None
        if pr_prev is None or pr_last is None or abs(pr_last - pr_prev) <= 1e-10:
            continue
        d_pack = pr_last - pr_prev
        bar_pack = (pr_prev + pr_last) / 2
        for r in rows:
            rp, rl = _rate(r["prev"], k) or 0, _rate(r["last"], k) or 0
            wp = _denom(r["prev"], k) / dp_tot if dp_tot > 0 else 0
            wl = _denom(r["last"], k) / dl_tot if dl_tot > 0 else 0
            rate_cur = ck * (((wp + wl) / 2) * (rl - rp) / d_pack)
            mix_cur = ck * ((((rp + rl) / 2) - bar_pack) * (wl - wp) / d_pack)
            e = acc[r["key"]]
            e["rate"] += rate_cur
            e["mix"] += mix_cur
            e["per"][k] = e["per"].get(k, 0) + rate_cur + mix_cur
            e["mix_per"][k] = e["mix_per"].get(k, 0) + mix_cur
    out = []
    for r in rows:
        e = acc[r["key"]]
        out.append({"key": r["key"], "total": e["rate"] + e["mix"], "rate": e["rate"], "mix": e["mix"],
                    "spend_share_prev": r["prev"]["spend"] / sp_prev if sp_prev > 0 else 0,
                    "spend_share_last": r["last"]["spend"] / sp_last if sp_last > 0 else 0,
                    "parts": {d["driver"]: e["per"][d["driver"]] for d in dec["drivers"] if d["driver"] in e["per"]},
                    "mix_parts": e["mix_per"]})
    out.sort(key=lambda a: -abs(a["total"]))
    return out


# ─── A ferramenta ────────────────────────────────────────────────────────────

_SQL = """
select {key} as k, min(moeda) as moeda_min, max(moeda) as moeda_max, sum(spend) as spend, sum(impressions) as impressions,
       sum(inline_link_clicks) as inline, sum(lpv) as lpv, sum(resultados) as results, sum(mql) as mqls
from ad_daily where dia between $1::date and $2::date and ($3::text is null or strpos(lower(anuncio), lower($3::text)) > 0)
group by 1"""
# Sem `having` de entrega: linha sem gasto nem impressão ainda traz LPV/resultado atribuído depois, e
# cortá-la mudava o total conforme o nível (lab, EI.31: conversão da página 19,143% por anúncio, 19,141% por campanha).


def _zero() -> dict:
    return {"spend": 0.0, "impressions": 0.0, "inline": 0.0, "lpv": 0.0, "results": 0.0, "mqls": 0.0}


async def _load(key_sql: str, token: str, sides: list[tuple[date, date]], contains: Optional[str]) -> tuple[dict, set]:
    """{chave: [contagens A, contagens B]} e as moedas. Uma consulta por semana de cada período, como a
    daily_series: no disco frio de produção, 28 dias x 12 packs numa consulta só estouraram os 8 s."""
    acc: dict[str, list[dict]] = {}
    moedas: set = set()
    for i, (start, stop) in enumerate(sides):
        d = start
        while d <= stop:
            end = min(stop, d + timedelta(days=DAY_CHUNK - 1))
            res = await _query(_SQL.format(key=key_sql), token, [d, end, contains], max_rows=MAX_KEYS, max_bytes=MAX_BYTES)
            if res.truncated:
                raise _InputError(f"Mais de {MAX_KEYS} linhas numa semana: a conta precisa de todas. Recorte "
                                  "com `anuncio_contem` ou use nivel conjunto/campanha.")
            for r in res.rows:
                moedas.update(m for m in (r.get("moeda_min"), r.get("moeda_max")) if m)
                c = acc.setdefault(str(r["k"]), [_zero(), _zero()])[i]
                for f in _FIELDS:
                    v = r.get(f)
                    if f == "mqls":  # NULL = MQL indisponível (cortes diferentes): vale para o período inteiro
                        c[f] = None if v is None or c[f] is None else c[f] + float(v)
                    else:
                        c[f] += float(v or 0)
            d = end + timedelta(days=1)
    return acc, moedas


def _money(v: Optional[float]) -> Optional[float]:
    return None if v is None else round(v, 2)


def _shown(driver: str, v: Optional[float]) -> Optional[float]:
    if v is None:
        return None
    return round(v * 100, 3) if driver in _RATIO else round(v, 2)


def _pct(part: Optional[float], whole: Optional[float]) -> Optional[float]:
    return round(part / whole * 100, 1) if part is not None and whole else None


def _side_summary(c: dict, target: str, start: Any, stop: Any) -> dict:
    s = {"inicio": start.isoformat(), "fim": stop.isoformat(), "gasto": _money(c["spend"]),
         "impressoes": int(c["impressions"]), "resultados": round(c["results"], 2), target: _money(_target_value(c, target))}
    if target == "cpmql":
        s["mqls"] = round(c["mqls"] or 0, 2)
    return s


async def run(scope: ChatScope, inp: dict) -> dict:
    target = str(inp.get("alvo") or "cpr").strip().lower()
    level = str(inp.get("nivel") or "anuncio").strip()
    if target not in ("cpr", "cpmql"):
        raise _InputError("`alvo` precisa ser cpr ou cpmql.")
    if level not in LEVELS:
        raise _InputError("`nivel` precisa ser anuncio, conjunto, campanha ou pack.")
    if scope.action_key is None:
        raise _InputError("Nenhum evento de conversao selecionado nesta conversa: sem evento nao existe resultado, "
                          "entao nao ha CPR (nem a conversao da pagina) para decompor. Escolha o evento e repita.")
    a, b = inp.get("periodo_a"), inp.get("periodo_b")
    if not isinstance(a, dict) or not isinstance(b, dict):
        raise _InputError("Informe `periodo_a` e `periodo_b`, cada um com `inicio` e `fim` (AAAA-MM-DD).")
    ((a0, a1), (b0, b1)), notes = _periods({"periodos": [a, b]}, scope)
    try:
        top = max(1, min(int(inp.get("top") or DEFAULT_TOP), MAX_TOP))
    except (TypeError, ValueError, OverflowError):
        raise _InputError("`top` precisa ser um inteiro.") from None
    contains = str(inp.get("anuncio_contem") or "").strip() or None

    for start, stop in ((a0, a1), (b0, b1)):
        if (stop - start).days + 1 > MAX_DAYS:
            raise _InputError(f"Periodo {start}..{stop} tem mais de {MAX_DAYS} dias: encurte-o.")
    acc, moedas = await _load(LEVELS[level], scope.token, [(a0, a1), (b0, b1)], contains)
    if len(moedas) > 1:
        raise _InputError(f"O recorte junta moedas diferentes ({', '.join(sorted(moedas))}): gasto nao se soma entre "
                          "moedas. Repita com os packs de uma moeda so.")
    rows = [{"key": k, "prev": v[0], "last": v[1]} for k, v in acc.items()]
    if target == "cpmql":
        if any(r[side]["mqls"] is None and r[side]["results"] > 0 for r in rows for side in ("prev", "last")):
            raise _InputError("MQL indisponivel neste recorte: ha linhas que juntam packs com cortes de MQL diferentes "
                              "(ou pack sem corte), entao o CPMQL nao existe aqui. Use alvo cpr ou nivel pack.")
    for r in rows:
        for side in ("prev", "last"):
            r[side]["mqls"] = r[side]["mqls"] or 0.0  # no CPR o MQL nao entra; no CPMQL, so e nulo sem resultado

    dec = decompose(rows, target)
    cp, cl = dec["counts"]
    payload: dict[str, Any] = {"alvo": target, "nivel": level,
                               "periodo_a": _side_summary(cp, target, a0, a1), "periodo_b": _side_summary(cl, target, b0, b1)}
    if notes:
        payload["nota"] = " ".join(notes)
    if dec["delta"] is None:
        what = "MQL" if target == "cpmql" else "resultado"
        gone = [p for p, c in (("A", cp), ("B", cl)) if c["impressions"] <= 0]
        why = (f"Periodo {' e '.join(gone)} sem entrega no recorte (0 impressoes)" if gone else
               f"Periodo {' e '.join(p for p, c in (('A', cp), ('B', cl)) if _target_value(c, target) is None)} sem "
               f"nenhum {what}: o {target.upper()} nao existe ali")
        payload["sem_decomposicao"] = f"{why}, entao nao ha variacao a decompor. Compare gasto e volume acima."
        return payload

    delta, tp = dec["delta"], dec["target_prev"]
    payload["variacao"] = {"absoluta": _money(delta), "pct": _pct(delta, tp),
                           "direcao": "subiu" if delta > 0 else "caiu" if delta < 0 else "estavel"}
    ads = attribute(rows, dec)
    fatores, sem_conta = [], []
    for d in dec["drivers"]:
        k = d["driver"]
        if d["status"] != "ok":
            sem_conta.append({"fator": k, "rotulo": LABELS[k], "a": _shown(k, d["rate_prev"]), "b": _shown(k, d["rate_last"]),
                              "motivo": "sem dado nos dois periodos" if d["status"] == "collapsed" else
                                        "zero ou sem dado num dos periodos (ex.: formulario instantaneo nao tem LPV)"})
            continue
        c = d["contribution"]
        fatores.append({"fator": k, "rotulo": LABELS[k], "a": _shown(k, d["rate_prev"]), "b": _shown(k, d["rate_last"]),
                        "variacao_pct": _pct(d["rate_last"] - d["rate_prev"], d["rate_prev"]),
                        "contribuicao": _money(c), "pct_da_variacao": _pct(c, delta),
                        "efeito": "encareceu" if c > 0 else "barateou" if c < 0 else "neutro"})
        if len(rows) > 1:
            fatores[-1]["por_mistura"] = _money(sum(x["mix_parts"].get(k, 0) for x in ads))
    fatores.sort(key=lambda f: -abs(f["contribuicao"] or 0))
    payload["fatores"] = fatores
    if any(k in _RATIO for k in (f["fator"] for f in fatores + sem_conta)):
        payload["em_pct"] = [f["fator"] for f in fatores + sem_conta if f["fator"] in _RATIO]
    sum_ok = delta - dec["residual"]
    payload["fechamento"] = {"soma_dos_fatores": _money(sum_ok), "variacao": _money(delta), "residuo": _money(dec["residual"])}
    if sem_conta:
        payload["fatores_sem_conta"] = sem_conta
        payload["fechamento"]["aviso"] = ("O residuo e a parte da variacao que nao tem fator dono, porque os fatores em "
                                          "fatores_sem_conta nao tem conta num dos periodos. Nao o atribua a nenhum fator.")
    if len(rows) > 1:
        rate_tot, mix_tot = sum(x["rate"] for x in ads), sum(x["mix"] for x in ads)
        payload["mistura"] = {"por_desempenho": _money(rate_tot), "por_mistura": _money(mix_tot),
                              "leitura": "por_desempenho = as linhas pioraram/melhoraram nas proprias taxas; por_mistura = "
                                         "a verba/volume migrou para linhas mais caras ou mais baratas que a media."}
        shown = [x for x in ads if abs(x["total"]) > 1e-9][:top]
        names: dict[str, Any] = {}
        if level in _NAMES_SQL and shown:
            names = {str(r["k"]): r["nome"] for r in (await _query(_NAMES_SQL[level], scope.token, [[x["key"] for x in shown]])).rows}
        by_key = {r["key"]: r for r in rows}
        top_rows = []
        for x in shown:
            r = by_key[x["key"]]
            item: dict[str, Any] = {"id": x["key"], "nome": names.get(x["key"])} if level in _NAMES_SQL else {"nome": x["key"]}
            item.update({"contribuicao": _money(x["total"]), "pct_da_variacao": _pct(x["total"], delta),
                         "por_desempenho": _money(x["rate"]), "por_mistura": _money(x["mix"]),
                         "gasto_pct_a": round(x["spend_share_prev"] * 100, 1), "gasto_pct_b": round(x["spend_share_last"] * 100, 1),
                         f"{target}_a": _money(_target_value(r["prev"], target)),
                         f"{target}_b": _money(_target_value(r["last"], target)),
                         "por_fator": {k: _money(v) for k, v in x["parts"].items()}})
            top_rows.append(item)
        payload["maiores_contribuintes"] = top_rows
        rest = [x for x in ads if abs(x["total"]) > 1e-9][top:]
        if rest:
            payload["demais"] = {"linhas": len(rest), "contribuicao": _money(sum(x["total"] for x in rest))}
    payload["linhas_com_entrega"] = sum(1 for r in rows if r["prev"]["impressions"] > 0 or r["last"]["impressions"] > 0)
    if not dec["min_volume_ok"]:
        payload["volume_baixo"] = (f"Menos de {MIN_IMPRESSIONS} impressoes ou {MIN_RESULTS} resultados num dos periodos: "
                                   "a decomposicao e instavel. Diga isso antes de tirar conclusao.")
    return payload


async def execute(scope: ChatScope, sb: Any, inp: dict, outcome_cls: Any) -> Any:
    t0 = time.perf_counter()
    summary = {k: inp.get(k) for k in ("periodo_a", "periodo_b", "alvo", "nivel", "anuncio_contem", "top") if inp.get(k) is not None}
    purpose = "decompondo a variacao do custo"

    def _ms() -> int:
        return int((time.perf_counter() - t0) * 1000)

    if not scope.token:
        return outcome_cls(TOOL_NAME, False, {"error": "Nenhum pack acessivel nesta conversa."}, _ms(), purpose,
                           error="sem escopo", input_summary=summary)
    try:
        payload = await run(scope, inp)
    except (_InputError, RuntimeError) as exc:
        msg = str(exc)
        if msg.startswith("57014"):
            msg = "A consulta passou do tempo limite do banco. Encurte os periodos ou recorte com `anuncio_contem`."
        return outcome_cls(TOOL_NAME, False, {"error": msg}, _ms(), purpose, error=str(exc)[:300], input_summary=summary)
    return outcome_cls(TOOL_NAME, True, payload, _ms(), purpose, rows=payload.get("linhas_com_entrega", 0), input_summary=summary)
