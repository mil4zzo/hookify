"""Ferramenta `get_lead_economics` do Chat Analista: CPL Max, CPL Real, Margem e Leads
com nota — os MESMOS números das colunas do Manager.

DE ONDE VEM CADA PARTE
- Linhas: `public.chat_manager_rankings` (migration 196), que é a função da tabela do
  Manager chamada como o ator, pelo token do escopo da mensagem. Mesma entrada da tela.
- Cadastro: `packs.lead_economics` de cada pack da conversa, lido pela leitura
  tolerante (`normalize_lead_economics`), como o `useLeadEconomicsByPack` da tela.
- Conta: `app.services.lead_economics` — espelho da conta TS, preso a ela pela fixture
  de paridade (test_lead_economics_compute.py). Nada de conta nova aqui: este módulo só
  escolhe linhas, filtra, ordena e formata.

O modelo nunca faz a conta: ele pede agrupamento, período e condições; a ferramenta
devolve a tabela pronta. "Média" é sempre a linha de média da tela (D27): ponderada
pelos leads com nota, nunca a média simples das margens.
"""
from __future__ import annotations

import asyncio
import math
import time
from datetime import date
from typing import Any, Callable, Optional

from app.core import config
from app.core.supabase_retry import with_postgrest_retry
from app.services import lead_economics as le
from app.services.chat.manager_link import manager_link, rule_tree
from app.services.chat import widgets
from app.services.chat.sandbox import cap_rows
from app.services.chat.scope import ChatScope
from app.services.manager_columns import as_row_payload

TOOL_NAME = "get_lead_economics"
# A função do Manager que a 196 embrulha. Trocar a do Manager sem trocar a da 196 faria o
# chat divergir da tela: test_chat_lead_economics cobra que as duas andem juntas.
WRAPPED_MANAGER_RPC = "fetch_manager_rankings_v205"

MAX_PERIODS = 8
MAX_CALLS = 12          # consultas por chamada (uma por periodo; pack a pack só com campanha em dois packs)
MAX_ROWS = 20000        # linhas por consulta; acima disso a resposta avisa que cortou
DEFAULT_LIMIT = 30
MAX_LIMIT = 200
MAX_LIMIT_WITH_BANDS = 20
MAX_UNAVAILABLE_LISTED = 20

_GROUPS = {"anuncio": "ad_name", "conjunto": "adset_id", "campanha": "campaign_id", "pack": "campaign_id"}
_METRICS = ("margem", "meta", "cpl_max", "cpl_real", "leads_com_nota", "gasto")
_OPS: dict[str, Callable[[float, float], bool]] = {
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
}
_STATUS = {"on_target": "na_meta", "below_target": "abaixo_da_meta", "loss": "prejuizo"}
# Link "Ver no Manager": aba e campos do motor de regra da tela. A meta não é campo de lá.
_LINK_TAB = {"anuncio": "por-anuncio", "conjunto": "por-conjunto", "campanha": "por-campanha"}
_LINK_FIELD = {"margem": "lead_margin", "cpl_max": "cpl_ceiling", "cpl_real": "cpl_actual",
               "leads_com_nota": "leads_scored", "gasto": "spend"}
_LINK_NAME = {"campanha_contem": "campaign_name", "conjunto_contem": "adset_name", "anuncio_contem": "ad_name"}
_LINK_NAMES_BY_GROUP = {"anuncio": {"anuncio_contem"}, "conjunto": {"conjunto_contem", "campanha_contem"},
                        "campanha": {"campanha_contem"}}
_WIDGET_COLUMNS = [("gasto", "Gasto", "money"), ("leads_com_nota", "Leads com nota", "number"),
                   ("cpl_max", "CPL Max", "money"), ("cpl_real", "CPL Real", "money"), ("margem_pct", "Margem", "percent")]
_REASONS = {
    "no-economics": "pack_sem_cadastro",
    "mixed-economics": "packs_com_cadastros_diferentes",
    "no-scored-leads": "sem_lead_com_nota",
    "no-period-split": "vigencia_sem_dado",
    "period-split-stale": "vigencia_sem_dado",
}

TOOL_DEFINITION: dict = {
    "name": TOOL_NAME,
    "description": (
        "Economia do lead — CPL Max, CPL Real, Margem (e a meta de margem) e Leads com nota — por anuncio, "
        "conjunto, campanha ou pack, com os MESMOS numeros das colunas do Manager. Use para lucro, teto de "
        "CPL, margem, 'abaixo da meta', 'prejuizo'. A conta e feita aqui: nunca a refaca nem a aproxime "
        "com outra metrica. Filtre por condicoes (ex.: margem > 10) e ordene aqui mesmo: a resposta traz "
        "quantas linhas passaram e a media delas (ponderada pelos leads com nota, como a linha de media "
        "da tela). Com `periodos` (ate 8, ex.: semanas), devolve a media de cada periodo e a `serie`: cada "
        "anuncio/conjunto/campanha com gasto, leads_com_nota, cpl_max, cpl_real e margem_pct em listas, uma "
        "posicao por periodo (null = sem conta naquele periodo), ordenada pelo gasto somado; agrupando por "
        "pack, cada pack em cada periodo. Dia a dia por anuncio, com outras metricas ao lado: daily_series."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "agrupar_por": {
                "type": "string", "enum": list(_GROUPS),
                "description": "anuncio (padrao, pelo nome), conjunto, campanha ou pack.",
            },
            "inicio": {"type": "string", "description": "AAAA-MM-DD. Sem `periodos`, obrigatorio (use o periodo da conversa se a pergunta nao der outro)."},
            "fim": {"type": "string", "description": "AAAA-MM-DD, inclusivo."},
            "periodos": {
                "type": "array", "maxItems": MAX_PERIODS,
                "items": {"type": "object", "properties": {"inicio": {"type": "string"}, "fim": {"type": "string"}},
                          "required": ["inicio", "fim"]},
                "description": "Para tendencia: lista de periodos; devolve so as medias de cada um.",
            },
            "campanha_contem": {"type": "string", "description": "Filtra pelo nome da campanha (contem, sem caixa)."},
            "conjunto_contem": {"type": "string", "description": "Filtra pelo nome do conjunto."},
            "anuncio_contem": {"type": "string", "description": "Filtra pelo nome do anuncio."},
            "condicoes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "metrica": {"type": "string", "enum": list(_METRICS)},
                        "op": {"type": "string", "enum": list(_OPS)},
                        "valor": {"type": "number", "description": "margem e meta em % (10 = 10%); cpl_max, cpl_real e gasto na moeda; leads_com_nota em quantidade."},
                    },
                    "required": ["metrica", "op", "valor"],
                },
                "description": "Todas precisam valer (E). Linha sem conta (indisponivel) nunca passa.",
            },
            "situacao": {
                "type": "array", "items": {"type": "string", "enum": list(_STATUS.values())},
                "description": "Margem diante da meta, como a cor da celula: na_meta, abaixo_da_meta, prejuizo.",
            },
            "ordenar_por": {"type": "string", "enum": list(_METRICS), "description": "Padrao: gasto."},
            "ordem": {"type": "string", "enum": ["desc", "asc"]},
            "limite": {"type": "integer", "description": f"Linhas devolvidas (padrao {DEFAULT_LIMIT}, max {MAX_LIMIT}). Contagens e medias usam TODAS."},
            "pular": {"type": "integer", "description": "So com `periodos`: pula as N primeiras linhas da `serie` (paginacao; o aviso_serie diz o proximo valor)."},
            "faixas": {"type": "boolean", "description": f"Detalhe por faixa de nota em cada linha (quantos leads em cada faixa e quanto cada faixa vale): peca para explicar POR QUE a margem e essa. Padrao false; com true, ate {MAX_LIMIT_WITH_BANDS} linhas."},
        },
    },
}


class _InputError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Entrada
# ---------------------------------------------------------------------------
def _parse_date(raw: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(raw or "").strip()[:10])
    except ValueError:
        raise _InputError(f"`{field}` precisa ser uma data AAAA-MM-DD.") from None


def _periods(inp: dict, scope: ChatScope) -> tuple[list[tuple[date, date]], list[str]]:
    raw = inp.get("periodos")
    pairs: list[tuple[Any, Any, str]] = []
    if isinstance(raw, list) and raw:
        if len(raw) > MAX_PERIODS:
            raise _InputError(f"No maximo {MAX_PERIODS} periodos por chamada.")
        for i, p in enumerate(raw):
            p = p if isinstance(p, dict) else {}
            pairs.append((p.get("inicio"), p.get("fim"), f"periodos[{i}]"))
    else:
        pairs.append((inp.get("inicio"), inp.get("fim"), ""))
    notes: list[str] = []
    out: list[tuple[date, date]] = []
    for a, b, label in pairs:
        start, stop = _parse_date(a, f"{label}.inicio" if label else "inicio"), _parse_date(b, f"{label}.fim" if label else "fim")
        if start > stop:
            start, stop = stop, start
        fs, fe = scope.fence_start, scope.fence_stop
        if fs and fe:
            if stop < fs or start > fe:
                raise _InputError(f"Periodo {start}..{stop} fora do historico disponivel ({fs} a {fe}).")
            if start < fs or stop > fe:
                notes.append(f"Periodo {start}..{stop} cortado ao historico disponivel ({max(start, fs)} a {min(stop, fe)}).")
                start, stop = max(start, fs), min(stop, fe)
        out.append((start, stop))
    return out, notes


def _conditions(inp: dict) -> list[tuple[str, str, float]]:
    raw = inp.get("condicoes") or []
    if not isinstance(raw, list):
        raise _InputError("`condicoes` precisa ser uma lista.")
    out = []
    for c in raw:
        if not isinstance(c, dict) or c.get("metrica") not in _METRICS or not isinstance(c.get("op"), str) or c["op"] not in _OPS:
            raise _InputError("Cada condicao precisa de `metrica` (" + ", ".join(_METRICS) + "), `op` (>, >=, <, <=) e `valor`.")
        try:
            value = float(c.get("valor"))
        except (TypeError, ValueError, OverflowError):
            raise _InputError("`valor` de condicao precisa ser numero.") from None
        if not math.isfinite(value):
            raise _InputError("`valor` de condicao precisa ser numero finito.")
        # Margem e meta em fração, como a regra da tela compara (evaluate.ts: alvo / 100):
        # 28 * 100 / 100 não volta a 28 no float, e a borda exata trocaria de lado.
        out.append((c["metrica"], c["op"], value / 100 if c["metrica"] in ("margem", "meta") else value))
    return out


def _text_filter(inp: dict, key: str) -> Optional[str]:
    s = str(inp.get(key) or "").strip()
    return s[:200] or None


# ---------------------------------------------------------------------------
# Leitura
# ---------------------------------------------------------------------------
def _load_by_pack(sb: Any, scope: ChatScope) -> dict[str, Optional[dict]]:
    ids = [p.pack_id for p in scope.packs]
    res = with_postgrest_retry(
        "chat:lead_economics:packs",
        lambda: sb.table("packs").select("id, lead_economics").in_("id", ids).execute(),
    )
    found = {str(r["id"]): r.get("lead_economics") for r in (res.data or []) if isinstance(r, dict) and r.get("id")}
    # Ordem dos packs da conversa: é a ordem das chaves que a resolução de linha sem pack_ids percorre.
    return {pid: le.normalize_lead_economics(found.get(pid)) for pid in ids}


def _period_cuts(by_pack: dict[str, Optional[dict]]) -> list[str]:
    """Espelho de `leadEconomicsPeriodCuts`: união dos inícios de vigência, em ordem."""
    return sorted({p["start"] for cfg in by_pack.values() if cfg for p in cfg.get("periods") or []})


def _fetch_rows(sb: Any, scope: ChatScope, *, start: date, stop: date, group_by: str, pack_ids: list[str],
                filters: dict, cuts: list[str]) -> tuple[list[dict], bool]:
    params = {
        "p_token": scope.token,
        "p_actor_id": scope.actor_id,
        "p_date_start": start.isoformat(),
        "p_date_stop": stop.isoformat(),
        "p_group_by": group_by,
        "p_pack_ids": pack_ids,
        "p_campaign_name_contains": filters.get("campanha_contem"),
        "p_adset_name_contains": filters.get("conjunto_contem"),
        "p_ad_name_contains": filters.get("anuncio_contem"),
        "p_lead_period_starts": cuts or None,
        "p_limit": MAX_ROWS,
    }
    call = lambda: with_postgrest_retry("chat:lead_economics:rows", lambda: sb.rpc("chat_manager_rankings", params).execute())  # noqa: E731
    try:
        res = call()
    except Exception as exc:  # noqa: BLE001
        # Disco frio: em 06/12 cada pack do EI.33 estourou os 8 s na 1ª leitura e levou 1 s na 2ª
        # (a leitura que estourou já trouxe as páginas para a memória). Uma segunda tentativa só.
        if getattr(exc, "code", None) != "57014":
            raise
        res = call()
    data = res.data if res else None
    if not data:
        return [], False
    payload = as_row_payload(data)  # os pedaços da v184 (um de metadados + um por coluna)
    rows = [r for r in (payload.get("data") or []) if isinstance(r, dict)]
    # Espelho de `attachLeadPeriodCuts`: a resposta traz só {trecho: histograma}; os cortes são os mandados.
    if cuts:
        for r in rows:
            h = r.get("leadscore_by_period")
            if isinstance(h, dict):
                r["leadscore_by_period"] = {"cuts": cuts, "histograms": h}
    has_more = bool((payload.get("pagination") or {}).get("has_more"))
    return rows, has_more


# ---------------------------------------------------------------------------
# Formatação
# ---------------------------------------------------------------------------
def _r(x: Optional[float], nd: int = 2) -> Optional[float]:
    return None if x is None else round(x, nd)


def _pct(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x * 100, 2)


def _fmt_score(score: float) -> str:
    """`formatLeadScore` (Intl pt-BR, até 6 casas): 12.5 → "12,5", 1000 → "1.000"."""
    text = f"{score:,.6f}".rstrip("0").rstrip(".")
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def _band_label(bands: list[dict], index: int) -> str:
    """`formatBandLabel` com o texto pt-BR da tela."""
    if len(bands) <= 1:
        return "todas as notas"
    nxt = bands[index + 1]["min"] if index + 1 < len(bands) else None
    own = bands[index]["min"]
    if index == 0:
        return "todas as notas" if nxt is None else f"abaixo de {_fmt_score(nxt)}"
    if own is None:
        return ""
    if nxt is None:
        return f"{_fmt_score(own)} ou mais"
    return f"{_fmt_score(own)} a menos de {_fmt_score(nxt)}"


def _bands_out(result: dict) -> list[dict]:
    bands = result["bands"]
    return [{
        "faixa": _band_label(bands, b["index"]),
        "produto": b["product"].get("name") or b["product"]["id"],
        "conversao_pct": round(b["conversion"] * 100, 4),
        "leads": b["leads"],
        "fatia_pct": _pct(b["share"]),
        "teto_por_lead": _r(b["ceiling_per_lead"]),
    } for b in bands]


def _metrics(m: dict) -> dict:
    status = le.lead_margin_status(m["margin"], m["target_margin"])
    return {
        "leads_com_nota": m["leads_scored"],
        "cpl_max": _r(m["cpl_ceiling"]),
        "cpl_real": _r(m["cpl_actual"]),
        "margem_pct": _pct(m["margin"]),
        "meta_pct": _pct(m["target_margin"]),
        "situacao": _STATUS.get(status or "", "sem_margem"),
        "amostra_baixa": m["low_sample"],
    }


def _summary_out(summary: dict) -> Optional[dict]:
    a = summary["aggregate"]
    if a is None:
        return None
    out = _metrics(a)
    out["linhas_com_margem"] = summary["rows_with_margin"]
    out["linhas_fora_da_meta"] = summary["rows_below_target"]
    # O aviso do cabeçalho da tela: linhas com lead ou gasto que a média não cobre.
    left_out = {k: v for k, v in (
        ("packs_com_cadastros_diferentes", summary["excluded_mixed"]),
        ("pack_sem_cadastro", summary["excluded_no_economics"]),
        ("vigencia_sem_dado", summary["excluded_no_period_split"]),
    ) if v}
    if left_out:
        out["linhas_fora_da_media"] = left_out
    return out


def _row_name(row: dict, group: str) -> dict:
    if group == "anuncio":
        return {"nome": row.get("ad_name") or row.get("group_key")}
    if group == "conjunto":
        return {"nome": row.get("adset_name") or row.get("group_key"), "campanha": row.get("campaign_name")}
    return {"nome": row.get("campaign_name") or row.get("group_key")}


# ---------------------------------------------------------------------------
# Filtro e ordem sobre valores EXATOS (o arredondamento é só da saída)
# ---------------------------------------------------------------------------
def _value(m: dict, spend: Optional[float], metric: str) -> Optional[float]:
    if metric == "gasto":
        return spend
    key = {"margem": "margin", "meta": "target_margin", "cpl_max": "cpl_ceiling",
           "cpl_real": "cpl_actual", "leads_com_nota": "leads_scored"}[metric]
    return m.get(key)


def _passes(m: dict, spend: Optional[float], conds: list[tuple[str, str, float]], situations: set[str]) -> bool:
    for metric, op, target in conds:
        v = _value(m, spend, metric)
        if v is None or not _OPS[op](v, target):
            return False
    if situations:
        status = _STATUS.get(le.lead_margin_status(m["margin"], m["target_margin"]) or "", "sem_margem")
        if status not in situations:
            return False
    return True


def _split_by_pack(pack_targets: list[tuple[str, list[str]]], rows: list[dict]) -> Optional[list[tuple[str, list[str], list[dict]]]]:
    """A consulta de todos os packs separada por pack, ou None se alguma linha soma dia de dois.

    `pack_ids` da linha são os packs (da seleção) dos anúncio-dia que ela soma: com um só, todos
    os dias dela são só desse pack, e ela é a mesma linha que a consulta só desse pack traria."""
    if any(len(r.get("pack_ids") or []) != 1 for r in rows):
        return None
    by_id: dict[str, list[dict]] = {}
    for r in rows:
        by_id.setdefault(str(r["pack_ids"][0]), []).append(r)
    return [(name, ids, by_id.get(ids[0], [])) for name, ids in pack_targets]


class _Item:
    """Uma linha com conta: o resultado exato, a linha crua (para a média; None num pack) e a saída."""

    def __init__(self, raw: Optional[dict], metrics: dict, spend: Optional[float], out: dict):
        self.raw, self.metrics, self.spend, self.out = raw, metrics, spend, out


def _evaluate(rows: list[dict], by_pack: dict, group: str) -> tuple[list[_Item], dict[str, int], list[dict]]:
    items: list[_Item] = []
    reasons: dict[str, int] = {}
    unavailable: list[dict] = []
    for row in rows:
        spend = le.row_spend(row.get("spend"))
        outcome = le.get_row_lead_economics(row, by_pack)
        if "result" not in outcome:
            reason = _REASONS[outcome["unavailable"]]
            reasons[reason] = reasons.get(reason, 0) + 1
            if reason != "sem_lead_com_nota" and len(unavailable) < MAX_UNAVAILABLE_LISTED:
                unavailable.append({**_row_name(row, group), "motivo": reason})
            continue
        r = outcome["result"]
        items.append(_Item(row, r, spend, {**_row_name(row, group), "gasto": _r(spend), **_metrics(r)}))
    return items, reasons, unavailable


def _pack_items(per_pack: list[tuple[str, list[str], list[dict]]], by_pack: dict) -> tuple[list[_Item], dict[str, int], list[dict]]:
    """Agrupar por pack: a linha de média de cada pack (sobre as campanhas dele), como a tela
    com SÓ esse pack selecionado — por isso só o cadastro dele."""
    items: list[_Item] = []
    reasons: dict[str, int] = {}
    unavailable: list[dict] = []
    for name, ids, rows in per_pack:
        summary = le.aggregate_rows_lead_economics(rows, {ids[0]: by_pack.get(ids[0])})
        spends = [s for s in (le.row_spend(r.get("spend")) for r in rows) if s is not None]
        spend = sum(spends) if spends else None
        if summary["aggregate"] is None:
            # Um pack tem um cadastro só: nunca "cadastros diferentes".
            if summary["excluded_no_period_split"]:
                reason = "vigencia_sem_dado"
            elif summary["excluded_no_economics"]:
                reason = "pack_sem_cadastro"
            else:
                reason = "sem_lead_com_nota"
            reasons[reason] = reasons.get(reason, 0) + 1
            if reason != "sem_lead_com_nota":
                unavailable.append({"nome": name, "motivo": reason})
            continue
        out = {"nome": name, "gasto": _r(spend), **_metrics(summary["aggregate"])}
        items.append(_Item(None, summary["aggregate"], spend, out))
    return items, reasons, unavailable


_SERIES_FIELDS = ("gasto", "leads_com_nota", "cpl_max", "cpl_real", "margem_pct")


def _series(rows_by_period: list[list[dict]], by_pack: dict, group: str, conds: list, situations: set[str],
            limit: int, skip: int) -> dict:
    """Vários períodos: cada linha (anúncio, conjunto, campanha) com uma lista por campo, uma
    posição por período (null = sem conta ou fora do filtro naquele período). Em colunas para
    caber: 5 semanas x 5 campos são ~250 bytes por anúncio. Ordem: gasto somado dos períodos."""
    n = len(rows_by_period)
    by_key: dict[str, list[Optional[_Item]]] = {}
    for i, rows in enumerate(rows_by_period):
        items, _, _ = _evaluate(rows, by_pack, group)
        for it in items:
            if _passes(it.metrics, it.spend, conds, situations):
                by_key.setdefault(str(it.raw.get("group_key")), [None] * n)[i] = it
    ordered = sorted(by_key.values(), key=lambda cells: -sum(c.spend or 0 for c in cells if c))
    out = []
    for cells in ordered[skip:skip + limit]:
        first = next(c for c in cells if c)
        row = {k: v for k, v in first.out.items() if k in ("nome", "campanha")}
        for f in _SERIES_FIELDS:
            row[f] = [c.out.get(f) if c else None for c in cells]
        out.append(row)
    lines, cut = cap_rows(out, limit, config.CHAT_SANDBOX_MAX_BYTES)
    res: dict[str, Any] = {"serie": lines, "serie_total": len(by_key), "serie_de": skip + 1 if lines else 0}
    if skip + len(lines) < len(by_key):
        # Paginar, e não filtrar: condição vale período a período e apagaria as semanas fracas.
        res["aviso_serie"] = (f"Mostrei {len(lines)} de {len(by_key)} (posicoes {skip + 1} a {skip + len(lines)} pelo "
                              f"gasto somado). Para as proximas, repita com pular={skip + len(lines)}.")
    return res


def _with_bands(it: _Item) -> dict:
    """A linha com o detalhe por faixa (ou por vigência, cada uma com as suas faixas)."""
    r = it.metrics
    if r.get("periods"):
        return {**it.out, "vigencias": [{
            "a_partir_de": p["start"] or "inicio",
            "leads_com_nota": p["result"]["leads_scored"],
            "cpl_max": _r(p["result"]["cpl_ceiling"]),
            "faixas": _bands_out(p["result"]),
        } for p in r["periods"]]}
    return {**it.out, "faixas": _bands_out(r)}


def _block(group: str, fetched: list[tuple[str, list[str], list[dict]]], all_rows: list[dict], by_pack: dict,
           conds: list, situations: set[str], order: Optional[tuple[str, bool, int, bool]]) -> dict:
    """A conta de um período (CPU pura: roda fora do event loop)."""
    if group == "pack":
        items, reasons, unavailable = _pack_items(fetched, by_pack)
        total = len(fetched)
    else:
        items, reasons, unavailable = _evaluate(all_rows, by_pack, group)
        total = len(all_rows)
    passed = [it for it in items if _passes(it.metrics, it.spend, conds, situations)]
    block: dict[str, Any] = {
        "linhas_total": total,
        "com_conta": len(items),
        "indisponiveis": reasons,
        # A linha de média da tela: TODAS as linhas (a sem lead com nota também gastou).
        "media_todas": _summary_out(le.aggregate_rows_lead_economics(all_rows, by_pack)),
    }
    if conds or situations:
        block["passaram_no_filtro"] = len(passed)
        # Por pack, cada linha já é uma média; somar packs contaria duas vezes a campanha que está em dois.
        if group != "pack":
            block["media_das_que_passaram"] = (
                _summary_out(le.aggregate_rows_lead_economics([it.raw for it in passed], by_pack)) if passed else None)
    if order:
        order_by, descending, limit, with_bands = order

        def key(it: _Item) -> tuple:
            v = _value(it.metrics, it.spend, order_by)
            return (v is None, -(v or 0) if descending else (v or 0))
        ordered = sorted(passed, key=key)[:limit]
        lines, cut = cap_rows([_with_bands(it) if with_bands else it.out for it in ordered], limit, config.CHAT_SANDBOX_MAX_BYTES)
        block["linhas"] = lines
        block["linhas_mostradas"] = len(lines)
        if cut == "bytes":
            block["aviso_linhas"] = "Resposta grande demais: mostrei menos linhas. Peca menos (limite) ou sem faixas."
        if unavailable:
            block["sem_conta"] = unavailable
    return block


# ---------------------------------------------------------------------------
# A ferramenta
# ---------------------------------------------------------------------------
async def run(scope: ChatScope, sb: Any, inp: dict) -> dict:
    """Devolve o payload do tool_result. Erro de entrada levanta `_InputError` (vira mensagem ao modelo)."""
    group = inp.get("agrupar_por") or "anuncio"
    if not isinstance(group, str) or group not in _GROUPS:
        raise _InputError("`agrupar_por` precisa ser anuncio, conjunto, campanha ou pack.")
    periods, notes = _periods(inp, scope)
    conds = _conditions(inp)
    raw_sit = inp.get("situacao") or []
    raw_sit = [raw_sit] if isinstance(raw_sit, str) else raw_sit
    # Valor desconhecido não pode sumir calado: o filtro sumiria e a lista viria inteira.
    if not isinstance(raw_sit, list) or any(s not in _STATUS.values() for s in raw_sit):
        raise _InputError("`situacao` aceita: " + ", ".join(_STATUS.values()) + ".")
    situations = set(raw_sit)
    order_by = inp.get("ordenar_por") or "gasto"
    if order_by not in _METRICS:
        raise _InputError("`ordenar_por` aceita: " + ", ".join(_METRICS) + ".")
    descending = inp.get("ordem") != "asc"
    try:
        limit = DEFAULT_LIMIT if inp.get("limite") is None else max(1, min(int(inp["limite"]), MAX_LIMIT))
    except (TypeError, ValueError, OverflowError):
        limit = DEFAULT_LIMIT
    # Detalhe por faixa pesa (um cadastro real tem 14 faixas): só quando pedido, e com teto de linhas.
    with_bands = inp.get("faixas") is True and group != "pack"
    if with_bands:
        limit = min(limit, MAX_LIMIT_WITH_BANDS)
    filters = {k: _text_filter(inp, k) for k in ("campanha_contem", "conjunto_contem", "anuncio_contem")}
    try:
        skip = max(0, int(inp.get("pular") or 0))
    except (TypeError, ValueError, OverflowError):
        raise _InputError("`pular` precisa ser um inteiro.") from None

    all_ids = [p.pack_id for p in scope.packs]
    pack_targets = [(p.name, [p.pack_id]) for p in scope.packs] if group == "pack" else [("", all_ids)]
    # Por pack, a média de todos é a tela com TODOS os packs juntos: uma consulta a mais
    # (concatenar os packs contaria duas vezes a campanha que está em dois).
    combined_call = group == "pack" and len(pack_targets) > 1
    # Por pack, a consulta de todos já se separa por pack (ver `_split_by_pack`): uma por período.
    # Pack a pack só quando uma campanha está em dois packs, e aí o teto vale para essas.
    calls = len(periods)
    if calls > MAX_CALLS:
        raise _InputError(f"Consultas demais ({calls} periodos); o teto e {MAX_CALLS}.")

    by_pack = await asyncio.to_thread(_load_by_pack, sb, scope)
    if not any(by_pack.values()):
        return {"indisponivel": "Nenhum pack desta conversa tem a economia do lead cadastrada "
                                "(produtos e faixas de nota, na configuracao do pack).",
                "packs": [p.name for p in scope.packs]}
    cuts = _period_cuts(by_pack)

    results = []
    rows_by_period: list[list[dict]] = []
    for start, stop in periods:
        def fetch(ids: list[str]):
            return asyncio.to_thread(_fetch_rows, sb, scope, start=start, stop=stop, group_by=_GROUPS[group],
                                     pack_ids=ids, filters=filters, cuts=cuts)
        all_rows, truncated = await fetch(all_ids)
        fetched = [(name, ids, all_rows) for name, ids in pack_targets]
        if combined_call:
            fetched = _split_by_pack(pack_targets, all_rows)
            if fetched is None:
                calls += len(pack_targets)
                if calls > MAX_CALLS:
                    raise _InputError(f"Ha campanha em mais de um pack: por pack, cada periodo vira {len(pack_targets) + 1} "
                                      f"consultas e o teto e {MAX_CALLS}. Peca menos periodos ou menos packs.")
                fetched = []
                for name, ids in pack_targets:
                    rows, more = await fetch(ids)
                    truncated = truncated or more
                    fetched.append((name, ids, rows))
        # Por pack as linhas são poucas (uma por pack): vêm também com vários períodos (série por pack).
        order = (order_by, descending, limit, with_bands) if len(periods) == 1 or group == "pack" else None
        block = {"inicio": start.isoformat(), "fim": stop.isoformat(),
                 **await asyncio.to_thread(_block, group, fetched, all_rows, by_pack, conds, situations, order)}
        if truncated:
            block["aviso"] = f"Mais de {MAX_ROWS} linhas: a conta cobre so as {MAX_ROWS} de maior gasto. Filtre por nome."
        results.append(block)
        rows_by_period.append(all_rows)

    payload: dict[str, Any] = {"agrupamento": group}
    if len(results) == 1:
        payload.update(results[0])
    else:
        payload["periodos"] = results
        if group != "pack":
            payload.update(await asyncio.to_thread(_series, rows_by_period, by_pack, group, conds, situations, limit, skip))
    if any(f for f in filters.values()):
        payload["filtro_de_nome"] = {k: v for k, v in filters.items() if v}
    if len(periods) == 1 and group != "pack":
        payload.update(_link(scope, periods[0], group, inp, situations, filters))
    if notes:
        payload["nota"] = " ".join(notes)
    return payload


def _link(scope: ChatScope, period: tuple[date, date], group: str, inp: dict, situations: set[str],
          filters: dict) -> dict:
    """`ver_no_manager`: a mesma lista na tela (entradas já validadas por `run`)."""
    rules: list[dict] = []
    left_out = False
    for k, v in filters.items():
        if not v:
            continue
        # Aqui o nome filtra os anúncio-dia ANTES de somar; lá filtra a linha pronta. Só é o
        # mesmo corte no nível da linha ou acima (o conjunto tem uma campanha só).
        if k in _LINK_NAMES_BY_GROUP[group]:
            rules.append({"field": _LINK_NAME[k], "operator": "contains", "value": v})
        else:
            left_out = True
    for c in inp.get("condicoes") or []:
        if c["metrica"] in _LINK_FIELD:
            # Margem em %, como o campo da tela recebe (ele divide por 100).
            rules.append({"field": _LINK_FIELD[c["metrica"]], "operator": c["op"], "value": str(c["valor"])})
        else:
            left_out = True
    if situations:
        back = {v: k for k, v in _STATUS.items()}
        rules.append({"field": "lead_margin_status", "operator": "has_any", "value": sorted(back[s] for s in situations)})
    out = {"ver_no_manager": manager_link(scope, *period, tab=_LINK_TAB[group], rules=rule_tree(rules))}
    if left_out:
        out["ver_no_manager_aviso"] = ("O link abre sem parte dos filtros (meta, ou nome de outro nivel), "
                                       "entao la aparecem mais linhas que aqui.")
    return out


async def execute(scope: ChatScope, sb: Any, inp: dict, outcome_cls: Any) -> Any:
    t0 = time.perf_counter()
    summary = {k: inp.get(k) for k in ("agrupar_por", "inicio", "fim", "periodos", "condicoes", "situacao",
                                         "ordenar_por", "limite", "pular", "campanha_contem", "conjunto_contem", "anuncio_contem")
               if inp.get(k) is not None}
    purpose = "calculando CPL Max e margem" + (f" por {inp.get('agrupar_por')}" if inp.get("agrupar_por") else "")

    def _ms() -> int:
        return int((time.perf_counter() - t0) * 1000)

    if not scope.token:
        return outcome_cls(TOOL_NAME, False, {"error": "Nenhum pack acessivel nesta conversa."}, _ms(), purpose,
                           error="sem escopo", input_summary=summary)
    try:
        payload = await run(scope, sb, inp)
    except _InputError as exc:
        return outcome_cls(TOOL_NAME, False, {"error": str(exc)}, _ms(), purpose, error=str(exc), input_summary=summary)
    except Exception as exc:  # noqa: BLE001 — só o teto do banco vira conselho; o resto segue para o handler geral
        if getattr(exc, "code", None) != "57014":
            raise
        msg = "A consulta passou do tempo limite do banco. Encurte o periodo ou filtre por nome (campanha_contem, conjunto_contem, anuncio_contem)."
        return outcome_cls(TOOL_NAME, False, {"error": msg}, _ms(), purpose, error="57014", input_summary=summary)
    rows = len(payload.get("linhas") or []) if "linhas" in payload else len(payload.get("serie") or payload.get("periodos") or [])
    # O link vai no rodapé da tabela que a tela desenha; o modelo não precisa dele.
    link = payload.pop("ver_no_manager", None)
    widget = None
    if link and "linhas" in payload:
        total = payload.get("passaram_no_filtro", payload.get("com_conta"))
        widget = widgets.ad_list(_WIDGET_COLUMNS, payload["linhas"], total, link, payload.get("ver_no_manager_aviso"),
                                 destaque="margem_pct")
    return outcome_cls(TOOL_NAME, True, payload, _ms(), purpose, rows=rows, input_summary=summary, widget=widget)
