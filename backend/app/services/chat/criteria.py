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

ESCOPO (v1): so condicoes de METRICA
  Campo de dimensao (tags, status, pack, conta, nomes, data, colunas da planilha) marca
  o criterio inteiro como "nao aplicavel no chat": o modelo usa o corte padrao e DIZ
  isso. Aplicar metade de um criterio mudaria quem passa, sem avisar. Em 2026-09-13 todo
  criterio salvo no laboratorio era `impressions > 3000` ou vazio.

PARIDADE: supabase/tests/150_criterio_diferencial.py roda o avaliador da tela (tsx) e
este SQL sobre os mesmos anuncios e compara quem passa. 2026-09-13: 219 criterios x 77 e
198 anuncios, zero divergencias.

RESIDUAL CONHECIDO — e a tela que foge da propria doutrina, nao o chat
  Em website_ctr, connect_rate, page_conv, cpm e frequency, `getMetricNumericValueOrNull`
  devolve o 0 que a RPC fabrica quando o divisor e zero, em vez de "sem dado" (hook, CTR e
  os custos checam o divisor; essas cinco nao). O chat segue a regra dos tres estados.
  Num criterio sobre essas cinco, anuncio com divisor zero passa na tela e nao no chat.
  No laboratorio: 30 de 3.437 grupos sem impressoes, 43 sem clique no link, 79 sem LPV.
  Os dois packs do diferencial nao tem esses casos, e o criterio salvo de todo usuario
  (impressoes) nao usa essas metricas. A correcao e no calculations.ts.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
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
_EVENT_METRICS = frozenset({"results", "cpr", "page_conv"})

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
                              formula.group(1).strip(), "`ratio`" in body)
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
    unsupported: list[str] = field(default_factory=list)


def _leaf(node: dict, ctx: _Ctx) -> tuple[str, Optional[str]]:
    field_id = str(node.get("field") or "")
    if field_id.startswith("custom:"):
        ctx.unsupported.append("colunas da planilha")
        return "true", None
    if field_id in DIMENSION_FIELD_LABELS:
        ctx.unsupported.append(DIMENSION_FIELD_LABELS[field_id])
        return "true", None
    spec = metric_specs().get(field_id)
    if spec is None:
        return "true", None              # fora do registro: a tela ignora a condicao

    expr = "NULL::numeric" if (field_id in _EVENT_METRICS and not ctx.has_event) else spec.formula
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


def _group(nodes: list, logic: str, ctx: _Ctx) -> tuple[str, Optional[str]]:
    if not nodes:
        return "true", None              # grupo vazio nao restringe
    compiled = [_node(n, ctx) for n in nodes]
    joiner_sql = " or " if logic == "OR" else " and "
    joiner_pt = " ou " if logic == "OR" else " e "
    sql = "(" + joiner_sql.join(s for s, _ in compiled) + ")"
    humans = [h for _, h in compiled if h]
    if not humans:
        return sql, None
    human = humans[0] if len(humans) == 1 else "(" + joiner_pt.join(humans) + ")"
    return sql, human


def _node(node: Any, ctx: _Ctx) -> tuple[str, Optional[str]]:
    if isinstance(node, dict) and node.get("type") == "group":
        children = node.get("conditions") if isinstance(node.get("conditions"), list) else []
        return _group(children, "OR" if node.get("logic") == "OR" else "AND", ctx)
    return _leaf(node if isinstance(node, dict) else {}, ctx)


def compile_criteria(tree: Any, *, has_event: bool) -> CompiledCriteria:
    """Arvore do banco -> SQL + portugues. Nunca levanta."""
    if not isinstance(tree, dict):
        return CompiledCriteria("none")
    # normalizeRuleTree: na RAIZ so ficam nos de condicao ou grupo
    raw = tree.get("conditions") if isinstance(tree.get("conditions"), list) else []
    roots = [n for n in raw if isinstance(n, dict) and n.get("type") in ("condition", "group")]
    if not roots:
        return CompiledCriteria("none")
    ctx = _Ctx(has_event=has_event)
    sql, human = _group(roots, "OR" if tree.get("logic") == "OR" else "AND", ctx)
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


def resolve_criteria(sb: Any, user_id: str, has_event: bool) -> CompiledCriteria:
    """Le e traduz o criterio de quem pergunta. Falha de leitura nao derruba a mensagem:
    vira 'unavailable' e o modelo usa o corte padrao dizendo por que."""
    try:
        tree = load_criteria(sb, user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[chat] nao consegui ler o criterio de validacao: %s", type(exc).__name__)
        return CompiledCriteria("unavailable")
    return compile_criteria(tree, has_event=has_event)
