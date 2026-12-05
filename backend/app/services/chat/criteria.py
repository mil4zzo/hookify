"""Criterio de validacao do usuario, traduzido para o SQL do chat.

O QUE O CRITERIO DECIDE
  "A partir de quando um anuncio ja tem amostra suficiente para ser julgado." Mora em
  `user_preferences.validation_criteria` — e do USUARIO, nao do pack (decisao fechada:
  memoria pack_owned_judgment_no_inheritance). Na tela e avaliado por `rowMatchesRules`
  (frontend/lib/rules/evaluate.ts) sobre as linhas da RPC do Manager agrupadas por NOME,
  no periodo da tela. So decide QUEM entra em ranking/julgamento; media e total sao
  sempre de todos os anuncios (memoria metrics_all_ads_validation_only_for_judgment).

O QUE ESTE MODULO FAZ
  Traduz a arvore para uma expressao SQL booleana sobre agregados de `ad_daily`
  agrupado por `anuncio`, para o modelo usar em `having (...)`, com a MESMA semantica do
  avaliador da tela, copiada regra a regra:
    - E/OU por nivel; subgrupo vazio nao restringe; arvore vazia = sem criterio;
    - condicao malformada (campo fora do registro, valor que nao vira numero) e
      IGNORADA (verdadeira) — nao reprova o anuncio;
    - "sem dado" (divisor zero) nao casa com a condicao NEM com a contraria;
    - porcentagem gravada na escala digitada (`2` = 2%), dividida por 100 so nas
      metricas de razao;
    - igualdade com tolerancia de 0,0001;
    - o valor passa pelo Number() do JavaScript (texto vazio vira 0, virgula decimal).
  A formula de cada metrica sai do dicionario do chat (metrics_dictionary.md) — o mesmo
  texto que o modelo le e que o diferencial views x RPC ja provou.

CAMPOS DE DIMENSAO (desde 2026-09-23; antes, so metrica)
  Tags, status, pack, conta, campanha/conjunto (id e nome), nome do criativo, ID do
  anuncio, data de criacao e anuncios ativos viram SQL tambem, com a regra de cada um
  copiada de evaluate.ts (semantica "ALGUM" nos multivalorados; negativos de texto pedem
  TODOS; status pela contagem de ativos e depois pelos motivos de pausa; data de criacao
  pela MENOR do criativo, em UTC). As condicoes de dimensao de um mesmo nivel viram UMA
  subconsulta em `ads` agrupada por criativo (`anuncio in (...)`) no mesmo `having` — e
  so por isso a consulta do modelo precisa ser sobre `ad_daily` agrupado por `anuncio`,
  sem juntar `ads` (o `anuncio` sem prefixo ficaria ambiguo). Um criativo sem nenhuma
  variacao no periodo nao passa em condicao de dimensao nenhuma, nem nas negativas —
  so acontece se o modelo consultar fora do periodo da conversa.

  QUAIS VARIACOES CONTAM (a mesma regra da RPC desde a v155): as que ENTREGARAM no
  periodo e as que estavam ENTREGAVEIS nele sem entregar (inventario: `ativo_de` /
  `ativo_ate` em `ads`, migration 176). O periodo e o da CONVERSA (o da tela quando ela
  nasceu), passado a compile_criteria. A primeira versao contava so quem entregou, e
  errava justamente a pergunta de gestor: no lab, 36 criativos "ativos" contra 42 na
  tela, num pack — a variacao ativa que nao gastou no periodo sumia.

  DESVIO DELIBERADO: `ad_id` na linha agregada da tela e o do REPRESENTANTE (a variacao
  de mais impressao); aqui e "alguma variacao tem esse ID". O representante e acidente
  de implementacao, nao uma pergunta que alguem faz.

  Colunas da planilha (`custom:*`) continuam fora: dependem do histograma por lead
  (migration 140), que nao esta nas views. Com elas o criterio inteiro vira "nao
  aplicavel" e o modelo usa o corte padrao dizendo por que — aplicar metade mudaria
  quem passa sem avisar.

PARIDADE: supabase/tests/150_criterio_diferencial.py roda o avaliador da tela (tsx) e
este SQL sobre os mesmos anuncios e compara quem passa. 2026-09-13: 219 criterios x 77 e
198 anuncios, zero divergencias.

DUAS REGRAS QUE A TELA PASSOU A SEGUIR EM 2026-09-14 (e o chat ja seguia/passou a seguir)
  - divisor zero e "sem dado" tambem em website_ctr, connect_rate, page_conv, cpm e
    frequency (a leitura da tela lia o 0 fabricado pela RPC);
  - metrica de video em anuncio de IMAGEM nao se aplica, inclusive plays e thruplays (a
    Meta manda plays espurios; a view chat.ad_daily entrega essas colunas NULL).
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Any, Optional

from app.core.supabase_retry import with_postgrest_retry

logger = logging.getLogger(__name__)

# Campos de DIMENSAO do registro da tela (frontend/lib/rules/fields.ts, DIMENSION_FIELDS),
# com o nome que o usuario reconhece. test_chat_criteria confere a lista contra o arquivo.
DIMENSION_FIELD_LABELS: dict[str, str] = {
    "tags": "tags",
    "ad_name": "nome do criativo",
    "status": "status",
    "active_count": "anúncios ativos",
    "meta_created_time": "data de criação",
    "ad_id": "ID do anúncio",
    "pack_ids": "pack",
    "account_ids": "conta",
    "campaign_ids": "campanha",
    "adset_ids": "conjunto",
    "campaign_name": "nome da campanha",
    "adset_name": "nome do conjunto",
}

# Metricas que dependem do evento da conversa: sem evento, a tela le "sem dado"
# (getResultsForActionType devolve null sem actionType) e a view le 0.
EVENT_METRICS = frozenset({"results", "cpr", "page_conv"})

# Metricas que o CRITERIO nao consegue aplicar: a economia do lead (179/184) so existe na
# ferramenta get_lead_economics (conta em Python sobre o cadastro de cada pack), e o
# criterio e um `having` em SQL sobre ad_daily. Condicao sobre elas deixa o criterio
# inteiro "nao aplicavel" (dito ao usuario), nunca ignorada calada.
# Metrica nova na tela entra aqui ou no dicionario — test_chat_criteria cobra.
NOT_IN_CHAT_METRICS: dict[str, str] = {
    "leads_scored": "leads com nota",
    "cpl_ceiling": "CPL Max",
    "cpl_actual": "CPL Real",
    "lead_margin": "margem do lead",
    # Não é métrica: é o campo "Margem vs meta" (fields.ts, LEAD_MARGIN_STATUS_FIELD_ID).
    # Sem esta linha caía em "fora do registro" e era IGNORADO calado.
    "lead_margin_status": "margem vs meta",
}

_SECTION = re.compile(r"^### ([a-z0-9_]+)\s*$", re.M)
_FORMULA = re.compile(r"`Fórmula:\s*([^`]+)`")
_LABEL = re.compile(r"\*\*([^*]+)\*\*")
_OP_PT = {">": ">", "<": "<", ">=": "≥", "<=": "≤", "=": "=", "!=": "≠"}


@dataclass(frozen=True)
class MetricSpec:
    key: str
    label: str
    formula: str
    ratio: bool      # `ratio` no dicionario = formatKind ratioPercent na tela (0-1)
    money: bool = False   # "Em `moeda`" no dicionario


@lru_cache(maxsize=1)
def metric_specs() -> dict[str, MetricSpec]:
    """As metricas do dicionario: rotulo, formula e se e razao."""
    from app.services.chat.prompt import load_dictionary  # tardio: prompt importa este modulo

    parts = _SECTION.split(load_dictionary())
    out: dict[str, MetricSpec] = {}
    for i in range(1, len(parts) - 1, 2):
        key, body = parts[i], parts[i + 1].split("\n## ")[0]
        formula = _FORMULA.search(body)
        if not formula:
            continue
        label = _LABEL.search(body)
        out[key] = MetricSpec(key, label.group(1).strip() if label else key,
                              formula.group(1).strip(), "`ratio`" in body, "`moeda`" in body)
    return out


def js_number(value: Any) -> Optional[float]:
    """O `Number(String(value ?? "").replace(",", "."))` do avaliador, com as esquisitices
    do JavaScript que mudam o resultado: texto vazio e 0, so a PRIMEIRA virgula vira
    ponto, espacos nas pontas nao contam, `0x10` vale 16, `1_000` nao vale. Devolve None
    quando o JavaScript daria NaN ou infinito — a tela ignora a condicao nesses casos."""
    if isinstance(value, bool):
        return None                      # Number("true") e NaN
    if isinstance(value, (int, float)):
        x = float(value)
        return x if math.isfinite(x) else None
    if isinstance(value, list):          # String(["3"]) === "3"
        text = ",".join("" if v is None else str(v) for v in value)
    else:
        text = "" if value is None else str(value)
    text = text.replace(",", ".", 1).strip()
    if text == "":
        return 0.0
    for prefix, base in (("0x", 16), ("0o", 8), ("0b", 2)):
        if text.lower().startswith(prefix):
            try:
                return float(int(text[2:], base))
            except ValueError:
                return None
    if not re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", text):
        return None
    x = float(text)
    return x if math.isfinite(x) else None


def _literal(x: float) -> str:
    return f"({x!r}::numeric)"


def _human_number(x: float, ratio: bool) -> str:
    if ratio:
        s = f"{x:.4f}".rstrip("0").rstrip(".").replace(".", ",")
        return f"{s}%"
    if float(x).is_integer():
        return f"{int(x):,}".replace(",", ".")
    return f"{x:.4f}".rstrip("0").rstrip(".").replace(".", ",")


@dataclass
class CompiledCriteria:
    status: str                          # 'none' | 'ok' | 'unsupported' | 'unavailable'
    sql: Optional[str] = None            # expressao booleana para `having (...)`
    human: Optional[str] = None          # a regra em portugues, para dizer ao usuario
    unsupported_fields: list[str] = field(default_factory=list)


@dataclass
class _Ctx:
    has_event: bool
    labels: dict[str, str] = field(default_factory=dict)   # id -> nome (tag, pack), so para o texto
    member: str = "true"             # a variacao `_c` pertence ao periodo (ver _membership)
    unsupported: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Campos de dimensao
# ---------------------------------------------------------------------------
def js_string(value: Any) -> str:
    """O `String(x)` do JavaScript nos casos que um criterio gravado pode trazer."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _string_list(value: Any) -> list[str]:
    """toStringList da tela: so lista; cada item por String(); vazios saem."""
    if not isinstance(value, list):
        return []
    return [s for s in (js_string(v) for v in value) if s]


def _q(text: str) -> str:
    """Literal SQL de texto (standard_conforming_strings: so a aspa simples escapa)."""
    return "'" + text.replace("\x00", "").replace("'", "''") + "'"


def _text_array(values: list[str]) -> str:
    return "ARRAY[" + ",".join(_q(v) for v in values) + "]::text[]"


def _membership(period: Optional[tuple[date, date]]) -> str:
    """A variacao `_c` (linha de `ads`) conta para o criativo no periodo — a regra da RPC
    (v155): entregou nele, OU estava entregavel nele pelo inventario. Sem periodo (so em
    teste), toda variacao do pack conta."""
    if period is None:
        return "true"
    ini, fim = (_q(d.isoformat()) + "::date" for d in period)
    return (f"((_c.pack_id, _c.ad_id) in (select _d.pack_id, _d.ad_id from ad_daily _d "
            f"where _d.dia between {ini} and {fim}) "
            f"or (_c.ativo_de <= {fim} and _c.ativo_ate >= {ini}))")


@dataclass
class _Part:
    """Pedaco compilado. `dim=True`: `sql` e um predicado sobre o CRIATIVO inteiro,
    escrito com agregados sobre as variacoes `_c` do periodo (vai no `having` de uma
    subconsulta em `ads` agrupada por anuncio). `dim=False`: `sql` vai direto no `having`
    da consulta do modelo (metrica, ou constante de condicao ignorada).

    Por que a distincao: cada subconsulta em `ads` refaz o "quem pertence ao periodo"
    (~0,6 s com 10 packs no lab). Uma por condicao levou um criterio de seis condicoes a
    7,3 s, contra o teto de 10 s do sandbox. Juntando todas as condicoes de dimensao de
    um grupo numa subconsulta so, o custo fica o de UMA varredura."""
    sql: str
    human: Optional[str]
    dim: bool = False


def _dim(sql: str, human: Optional[str]) -> _Part:
    return _Part(sql, human, True)


def _where_creative(ctx: _Ctx, having: str) -> str:
    """O criativo da linha (`anuncio`, a chave do grupo da consulta do modelo), olhando
    TODAS as suas variacoes do periodo de uma vez, satisfaz `having`. `anuncio` fica FORA
    da subconsulta; dentro, alias `_c` sempre (sem prefixo seria a coluna de `ads`)."""
    return (f"(anuncio in (select _c.anuncio from ads _c where {ctx.member} "
            f"group by _c.anuncio having {having}))")


def _bo(pred: str) -> str:
    """ALGUMA variacao satisfaz `pred` — falso, e nao NULL, quando nenhuma responde."""
    return f"coalesce(bool_or({pred}), false)"


def _status_is(status: str) -> str:
    return "upper(coalesce(_c.status, '')) = " + _q(status)


# texto: o compareText da tela, sem diferenca de caixa (lower dos dois lados)
_TEXT_POSITIVE = {"contains", "starts_with", "ends_with", "equals", "matches_regex"}
_TEXT_NEGATIVE = {"not_contains": "contains", "not_equals": "equals"}
_TEXT_PT = {"contains": "contém", "not_contains": "não contém", "starts_with": "começa com",
            "ends_with": "termina com", "equals": "é", "not_equals": "não é",
            "matches_regex": "casa com a expressão"}
MAX_REGEX_LENGTH = 200   # o mesmo teto da tela (evaluate.ts)


def _text_match(col: str, op: str, target: str) -> str:
    v, t = f"lower(coalesce({col}, ''))", f"lower({_q(target)})"
    if op == "contains":
        return f"(strpos({v}, {t}) > 0)"
    if op == "starts_with":
        return f"starts_with({v}, {t})"
    if op == "ends_with":
        return f"(right({v}, {len(target)}) = {t})"
    if op == "equals":
        return f"({v} = {t})"
    return f"(coalesce({col}, '') ~* {_q(target)})"   # matches_regex


def _regex_ok(pattern: str) -> bool:
    """A tela ignora regex invalida ou longa demais. Invalida aqui derrubaria a CONSULTA
    inteira do modelo (erro do Postgres), entao ela sai antes, como condicao ignorada."""
    if len(pattern) > MAX_REGEX_LENGTH:
        return False
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


# a coluna de `ads` de cada campo de texto (o nome do criativo e a propria chave)
_TEXT_COLS = {"ad_name": "_c.anuncio", "ad_id": "_c.ad_id",
              "campaign_name": "_c.campanha", "adset_name": "_c.conjunto"}


def _text_leaf(field_id: str, op: str, value: Any, label: str) -> _Part:
    """Campo de texto. Multivalorado (nomes de campanha/conjunto, IDs das variacoes):
    positivo = ALGUM valor casa; negativo = NENHUM casa com o positivo correspondente
    (o "TODOS nao casam" da tela, dito ao contrario)."""
    col = _TEXT_COLS[field_id]
    if op in ("is_empty", "is_not_empty"):
        filled = _bo(f"btrim(coalesce({col}, '')) <> ''")
        return _dim(f"(not {filled})", f"{label} vazio") if op == "is_empty" else _dim(filled, f"{label} preenchido")

    target = "" if value is None else js_string(value)
    if not target:
        return _Part("true", None)                 # condicao incompleta nao restringe
    if op == "matches_regex" and not _regex_ok(target):
        return _Part("true", None)
    human = f"{label} {_TEXT_PT.get(op, op)} “{target}”"
    if op in _TEXT_POSITIVE:
        return _dim(_bo(_text_match(col, op, target)), human)
    if op in _TEXT_NEGATIVE:
        return _dim(f"(not {_bo(_text_match(col, _TEXT_NEGATIVE[op], target))})", human)
    return _Part("true", None)                     # operador desconhecido: compareText devolve true


_STATUS_PT = {"ACTIVE": "Ativo", "PAUSED": "Pausado", "ADSET_PAUSED": "Pausado (Conjunto)",
              "CAMPAIGN_PAUSED": "Pausado (Campanha)"}
_PAUSE_REASONS = ("PAUSED", "ADSET_PAUSED", "CAMPAIGN_PAUSED")


def _status_leaf(op: str, value: Any) -> _Part:
    """resolveRowStatuses da tela, na linha que agrega anuncios: com ALGUMA variacao
    ativa o criativo e so "Ativo"; sem nenhuma, casa com CADA motivo de pausa presente."""
    active = _bo(_status_is("ACTIVE"))
    if op == "is_active":
        return _dim(active, "ativo")
    if op == "is_paused":
        return _dim(f"(not {active})", "pausado")
    wanted = list(dict.fromkeys(s.upper() for s in _string_list(value)))
    if not wanted:
        return _Part("true", None)
    terms = [active] if "ACTIVE" in wanted else []
    terms += [f"(not {active} and {_bo(_status_is(r))})" for r in _PAUSE_REASONS if r in wanted]
    names = " ou ".join(_STATUS_PT.get(s, s) for s in wanted)
    if not terms:                                  # so status que a linha agregada nao tem
        return _Part("false", f"status {names}") if op != "has_none" else _Part("true", f"status não é {names}")
    inter = "(" + " or ".join(terms) + ")"
    if op == "has_none":
        return _dim(f"(not {inter})", f"status não é {names}")
    return _dim(inter, f"status {names}")


# multiselect: a coluna de `ads` que responde (pack_id e uuid: compara como texto)
_MULTISELECT_COLS = {"pack_ids": "_c.pack_id::text", "account_ids": "_c.conta",
                     "campaign_ids": "_c.campaign_id", "adset_ids": "_c.adset_id"}


def _multiselect_leaf(field_id: str, op: str, value: Any, label: str, ctx: _Ctx) -> _Part:
    """matchesMultiSelect da tela: ALGUMA variacao em algum dos escolhidos."""
    wanted = _string_list(value)
    if not wanted:
        return _Part("true", None)
    inter = _bo(f"{_MULTISELECT_COLS[field_id]} = any({_text_array(wanted)})")
    names = " ou ".join(ctx.labels.get(w, w) for w in wanted)
    if op == "has_none":
        return _dim(f"(not {inter})", f"{label} não é {names}")
    return _dim(inter, f"{label} {names}")


def _count_leaf(op: str, value: Any, label: str) -> _Part:
    """Anuncios ativos: quantas variacoes DO PERIODO estao ativas (sem escala, sem "sem
    dado")."""
    target = js_number(value)
    if target is None:
        return _Part("true", None)
    n = f"count(distinct _c.ad_id) filter (where {_status_is('ACTIVE')})"
    lit, shown = _literal(target), _human_number(target, False)
    if op in (">", "<", ">=", "<="):
        return _dim(f"({n} {op} {lit})", f"{label} {_OP_PT[op]} {shown}")
    if op == "=":
        return _dim(f"(abs({n} - {lit}) < 0.0001)", f"{label} = {shown}")
    if op == "!=":
        return _dim(f"(abs({n} - {lit}) >= 0.0001)", f"{label} ≠ {shown}")
    return _Part("true", None)


_DATE_PT = {">": "depois de", "<": "antes de", ">=": "a partir de", "<=": "até", "=": "em"}
_DAY = "to_char(_c.criado_em at time zone 'UTC', 'YYYY-MM-DD') collate \"C\""


def _date_leaf(op: str, value: Any, label: str) -> _Part:
    """Data de criacao da linha agregada = a MENOR entre as variacoes (meta_created_min),
    como YYYY-MM-DD em UTC e comparada como TEXTO (a tela compara strings). O min sai
    reescrito sem min(): "min > t" e "nenhuma <= t"; "min < t" e "alguma < t"."""
    filled = _bo("_c.criado_em is not null")
    if op == "is_empty":
        return _dim(f"(not {filled})", f"{label} vazia")
    if op == "is_not_empty":
        return _dim(filled, f"{label} preenchida")
    target = ("" if value is None else js_string(value))[:10]
    if not target:
        return _Part("true", None)
    t = _q(target) + ' collate "C"'
    if op == ">":
        sql = f"({filled} and not {_bo(f'{_DAY} <= {t}')})"
    elif op == ">=":
        sql = f"({filled} and not {_bo(f'{_DAY} < {t}')})"
    elif op == "<":
        sql = _bo(f"{_DAY} < {t}")
    elif op == "<=":
        sql = _bo(f"{_DAY} <= {t}")
    elif op == "=":
        sql = f"({_bo(f'{_DAY} = {t}')} and not {_bo(f'{_DAY} < {t}')})"
    else:
        return _Part("true", None)
    shown = f"{target[8:10]}/{target[5:7]}/{target[0:4]}" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", target) else target
    return _dim(sql, f"{label} {_DATE_PT[op]} {shown}")


_TAG_PT = {"has_any": ("tem a tag", " ou "), "has_all": ("tem as tags", " e "),
           "has_none": ("não tem a tag", " nem "), "has_exact": ("tem exatamente as tags", " e ")}


def _tags_leaf(op: str, value: Any, ctx: _Ctx) -> _Part:
    """rowMatchesTagFilter da tela. Tags sao do CRIATIVO (pelo nome): a view `tags` ja
    traz as dos donos dos packs, como a RPC. Operador desconhecido NAO casa (o switch da
    tela termina sem retorno, e undefined e falso)."""
    if not op:
        return _Part("true", None)               # normalizeTagFilterValue: sem operador

    def named(sub: str) -> str:                  # o nome do criativo esta no conjunto `sub`
        return _bo(f"_c.anuncio in ({sub})")

    tagged = named("select _t.anuncio from tags _t")
    if op == "is_empty":
        return _dim(f"(not {tagged})", "sem tag")
    if op == "is_not_empty":
        return _dim(tagged, "com alguma tag")
    wanted = list(dict.fromkeys(_string_list(value)))
    if not wanted:
        return _Part("true", None)
    arr = _text_array(wanted)
    if op in ("has_any", "has_none"):
        inter = named(f"select _t.anuncio from tags _t where _t.tag_id::text = any({arr})")
        sql = inter if op == "has_any" else f"(not {inter})"
    elif op == "has_all":
        sql = named(f"select _t.anuncio from tags _t where _t.tag_id::text = any({arr}) "
                    f"group by _t.anuncio having count(distinct _t.tag_id) = {len(wanted)}")
    elif op == "has_exact":
        sql = named(f"select _t.anuncio from tags _t group by _t.anuncio "
                    f"having count(distinct _t.tag_id) = {len(wanted)} and bool_and(_t.tag_id::text = any({arr}))")
    else:
        return _Part("false", "tag com operador desconhecido (ninguém passa, como na tela)")
    verbo, sep = _TAG_PT[op]
    return _dim(sql, f"{verbo} {sep.join(ctx.labels.get(w, 'uma tag apagada') for w in wanted)}")


def _dimension_leaf(field_id: str, op: str, value: Any, ctx: _Ctx) -> _Part:
    label = DIMENSION_FIELD_LABELS[field_id]
    if field_id == "tags":
        return _tags_leaf(op, value, ctx)
    if field_id == "status":
        return _status_leaf(op, value)
    if field_id == "active_count":
        return _count_leaf(op, value, label)
    if field_id == "meta_created_time":
        return _date_leaf(op, value, label)
    if field_id in _MULTISELECT_COLS:
        return _multiselect_leaf(field_id, op, value, label, ctx)
    if field_id in _TEXT_COLS:
        return _text_leaf(field_id, op, value, label)
    # campo novo na tela que ninguem ensinou aqui: o criterio inteiro vira "nao
    # aplicavel" (dito ao usuario), nunca uma condicao traduzida no chute
    ctx.unsupported.append(label)
    return _Part("true", None)


def _leaf(node: dict, ctx: _Ctx) -> _Part:
    field_id = str(node.get("field") or "")
    if field_id.startswith("custom:"):
        ctx.unsupported.append("colunas da planilha")
        return _Part("true", None)
    if field_id in DIMENSION_FIELD_LABELS:
        return _dimension_leaf(field_id, str(node.get("operator") or ""), node.get("value"), ctx)
    return _Part(*_metric_leaf(field_id, node, ctx))


def _metric_leaf(field_id: str, node: dict, ctx: _Ctx) -> tuple[str, Optional[str]]:
    if field_id in NOT_IN_CHAT_METRICS:
        ctx.unsupported.append(NOT_IN_CHAT_METRICS[field_id])
        return "true", None
    spec = metric_specs().get(field_id)
    if spec is None:
        return "true", None              # fora do registro: a tela ignora a condicao

    expr = "NULL::numeric" if (field_id in EVENT_METRICS and not ctx.has_event) else spec.formula
    op = str(node.get("operator") or "")
    if op == "is_empty":
        return f"(({expr}) is null)", f"{spec.label} não se aplica"
    if op == "is_not_empty":
        return f"(({expr}) is not null)", f"{spec.label} tem valor"

    target = js_number(node.get("value"))
    if target is None:
        return "true", None              # valor que nao vira numero: condicao ignorada
    shown = _human_number(target, spec.ratio)
    if spec.ratio:
        target = target / 100
    lit = _literal(target)
    if op in (">", "<", ">=", "<="):
        return f"coalesce(({expr}) {op} {lit}, false)", f"{spec.label} {_OP_PT[op]} {shown}"
    if op == "=":
        return f"coalesce(abs(({expr}) - {lit}) < 0.0001, false)", f"{spec.label} = {shown}"
    if op == "!=":
        return f"coalesce(abs(({expr}) - {lit}) >= 0.0001, false)", f"{spec.label} ≠ {shown}"
    # operador desconhecido: a tela devolve verdadeiro para quem TEM valor
    return f"(({expr}) is not null)", f"{spec.label} tem valor"


def _group(nodes: list, logic: str, ctx: _Ctx) -> _Part:
    """E/OU de um nivel. As condicoes de dimensao do nivel viram UM predicado sobre o
    criativo (uma subconsulta so); E/OU sao associativos, entao `m1 e d1 e d2` e
    `m1 e (d1 e d2)`. Grupo so de dimensao sobe inteiro para o nivel de cima juntar."""
    if not nodes:
        return _Part("true", None)       # grupo vazio nao restringe
    parts = [_node(n, ctx) for n in nodes]
    joiner_sql = " or " if logic == "OR" else " and "
    joiner_pt = " ou " if logic == "OR" else " e "
    humans = [p.human for p in parts if p.human]
    human = None if not humans else humans[0] if len(humans) == 1 else "(" + joiner_pt.join(humans) + ")"
    dims = [p.sql for p in parts if p.dim]
    rows = [p.sql for p in parts if not p.dim]
    if dims and not rows:
        return _dim("(" + joiner_sql.join(dims) + ")", human)
    if dims:
        rows.append(_where_creative(ctx, "(" + joiner_sql.join(dims) + ")"))
    return _Part("(" + joiner_sql.join(rows) + ")", human)


def _node(node: Any, ctx: _Ctx) -> _Part:
    if isinstance(node, dict) and node.get("type") == "group":
        children = node.get("conditions") if isinstance(node.get("conditions"), list) else []
        return _group(children, "OR" if node.get("logic") == "OR" else "AND", ctx)
    return _leaf(node if isinstance(node, dict) else {}, ctx)


def compile_criteria(tree: Any, *, has_event: bool, labels: Optional[dict[str, str]] = None,
                     period: Optional[tuple[date, date]] = None) -> CompiledCriteria:
    """Arvore do banco -> SQL + portugues. Nunca levanta. `labels` (id -> nome de tag e
    de pack) so muda o texto para o usuario; o SQL compara sempre pelo id. `period` e o
    da conversa: decide quais variacoes contam nos campos de dimensao."""
    if not isinstance(tree, dict):
        return CompiledCriteria("none")
    # normalizeRuleTree: na RAIZ so ficam nos de condicao ou grupo
    raw = tree.get("conditions") if isinstance(tree.get("conditions"), list) else []
    roots = [n for n in raw if isinstance(n, dict) and n.get("type") in ("condition", "group")]
    if not roots:
        return CompiledCriteria("none")
    ctx = _Ctx(has_event=has_event, labels=dict(labels or {}), member=_membership(period))
    part = _group(roots, "OR" if tree.get("logic") == "OR" else "AND", ctx)
    sql = _where_creative(ctx, part.sql) if part.dim else part.sql
    human = part.human
    if ctx.unsupported:
        return CompiledCriteria("unsupported", unsupported_fields=sorted(set(ctx.unsupported)))
    if human is None:
        return CompiledCriteria("none")  # so condicoes ignoradas: nao restringe ninguem
    if human.startswith("(") and human.endswith(")"):
        human = human[1:-1]
    return CompiledCriteria("ok", sql=sql, human=human)


def load_criteria(sb: Any, user_id: str) -> Any:
    res = with_postgrest_retry(
        "chat:validation_criteria",
        lambda: sb.table("user_preferences").select("validation_criteria").eq("user_id", str(user_id)).limit(1).execute(),
    )
    rows = res.data or []
    return rows[0].get("validation_criteria") if rows else None


def _tag_ids(node: Any) -> set[str]:
    """Ids de tag citados em qualquer nivel da arvore (para dar nome a eles no texto)."""
    if isinstance(node, dict):
        if node.get("field") == "tags":
            return set(_string_list(node.get("value")))
        return set().union(*(_tag_ids(c) for c in node.get("conditions") or [] if isinstance(c, (dict, list))))
    return set()


def load_tag_names(sb: Any, ids: set[str], owner_ids: list[str]) -> dict[str, str]:
    """Nome das tags citadas — so as de quem pergunta e dos donos dos packs (o silo que a
    tela mostra). Sem esse filtro, um id qualquer gravado no criterio traria para o
    prompt o nome da tag de outro usuario."""
    if not ids or not owner_ids:
        return {}
    res = with_postgrest_retry(
        "chat:tag_names",
        lambda: sb.table("tags").select("id,name").in_("id", sorted(ids)).in_("user_id", owner_ids).execute(),
    )
    return {str(r["id"]): r["name"] for r in (res.data or [])}


def resolve_criteria(sb: Any, user_id: str, has_event: bool,
                     pack_names: Optional[dict[str, str]] = None,
                     owner_ids: Optional[list[str]] = None,
                     period: Optional[tuple[date, date]] = None) -> CompiledCriteria:
    """Le e traduz o criterio de quem pergunta. Falha de leitura nao derruba a mensagem:
    vira 'unavailable' e o modelo usa o corte padrao dizendo por que. Sem o nome de uma
    tag (leitura falhou), o texto diz "uma tag apagada" mas o SQL continua certo."""
    try:
        tree = load_criteria(sb, user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[chat] nao consegui ler o criterio de validacao: %s", type(exc).__name__)
        return CompiledCriteria("unavailable")
    labels = dict(pack_names or {})
    try:
        silo = list(dict.fromkeys([str(user_id), *(owner_ids or [])]))
        labels.update(load_tag_names(sb, _tag_ids(tree), silo))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[chat] nao consegui ler os nomes das tags do criterio: %s", type(exc).__name__)
    return compile_criteria(tree, has_event=has_event, labels=labels, period=period)
