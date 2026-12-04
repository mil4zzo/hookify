"""
Economia do lead — validação do cadastro de produtos e faixas do pack.

POR QUE EXISTE
--------------
`packs.lead_economics` (migration 179) é um documento jsonb e o banco só garante
que ele é null ou objeto (decisão D8): a validação do conteúdo vive na
aplicação. O endpoint `PATCH /packs/{id}/judgment` passa o que o cliente mandou
por aqui e grava o documento CANÔNICO devolvido — nunca o JSON cru.

ESPELHO DO FRONTEND
-------------------
Este arquivo é o espelho de `validateLeadEconomics` em
`frontend/lib/utils/leadEconomics.ts` (o contrato): mesma ordem de checagens,
mesmas mensagens, mesma dedupe, mesmo documento de saída. A tela valida antes de
enviar e mostra as mensagens; o backend recusa o que escapar com a primeira
delas. Mudar uma regra é mudar as duas — e a fixture compartilhada
`frontend/lib/utils/__tests__/fixtures/lead_economics_validation_cases.json`
(gerada por `frontend/scripts/generate-lead-economics-fixture.ts`, que roda o
validador TS) roda nos dois lados para pegar a divergência.

A leitura tolerante (`normalizeLeadEconomics`, que ignora as regras de nome) e a
CONTA (CPL Max, CPL Real, Margem, Leads com nota, por linha e na média — D27/D33)
também são espelhadas, na segunda metade deste arquivo, para o chat e o MCP lerem
os mesmos números da tela. A fixture
`frontend/lib/utils/__tests__/fixtures/lead_economics_compute_cases.json` (gerada
por `frontend/scripts/generate-lead-economics-compute-fixture.ts`) prende as duas
contas bit a bit: `backend/tests/test_lead_economics_compute.py`.

Onde Python e JS diferem por natureza, a diferença é neutralizada aqui:
- bool é subclasse de int no Python; no JS `typeof true` não é "number".
  Bool é recusado explicitamente como número.
- `str.strip()`/`str.split()` do Python conhecem espaços que o `trim()`/`\\s` do
  JS não conhece (e vice-versa, U+FEFF). O conjunto do JS está escrito à mão.
- `.length` do JS conta unidades UTF-16: um emoji vale 2. O limite de 60/40
  caracteres é medido igual.
- O `json.loads` do Python guarda inteiro exato; o `JSON.parse` do navegador
  arredonda acima de 2^53. Inteiro grande vira o double que o JS vai ler (ver
  `_to_finite`).

Id e nome passam por `_sanitize_text` antes de aparar: controle C0/DEL vira
espaço e surrogate sem par some. Não é diferença de runtime — é o Postgres, que
recusa U+0000 e surrogate solto dentro de jsonb (500 no PATCH inteiro).

DIVERGÊNCIA ACEITA, DEPENDENTE DO RUNTIME: A CHAVE DE NOME
----------------------------------------------------------
`product_name_key` usa `str.lower()`; o contrato usa `toLocaleLowerCase("pt-BR")`.
A regra é a mesma (minúscula completa do Unicode, com sigma final; nenhuma das
duas dobra "ß" em "ss" — por isso NÃO trocar por `casefold()`, que acusaria nome
duplicado onde a tela aceita). Mas cada runtime traz a SUA tabela Unicode: a
imagem de produção roda Python 3.11 (Unicode 14), o venv local 3.13 (15.1), e o
Node 22 e os navegadores atuais a 16. Conferido code point a code point (Python
3.12/3.13 × Node 22): as minúsculas coincidem em tudo, menos em 27 letras que
ganharam minúscula na 16 (cirílico U+1C89, latinas U+A7CB, U+A7CC, U+A7DA,
U+A7DC e 22 maiúsculas do alfabeto Garay). Dois produtos que só diferem na caixa
de uma dessas letras são "o mesmo nome" de um lado e nomes distintos do outro: a
tela recusa e o backend aceitaria — ou o contrário, com navegador mais velho que o
Python. A cada versão nova do Unicode a lista muda.

Aceita porque o efeito fica em alfabetos raros e só na regra de NOME: a leitura
tolerante do frontend (`normalizeLeadEconomics`) ignora as regras de nome, então
um cadastro que o backend gravou nunca some da tela por isso — no pior caso o
próximo salvamento cobra renomear o produto. Espelhar a tabela Unicode à mão
custaria mais do que o caso vale. A fixture de paridade evita esses code points de
propósito (o gerador recusa um caso com eles): o esperado dependeria da versão do
runtime, não da regra.

Plano: documentation/plano-economia-do-lead.md (seções 4 e 12.2).
"""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

LEAD_ECONOMICS_MAX_PRODUCTS = 10
LEAD_ECONOMICS_PRODUCT_ID_MAX = 40
LEAD_ECONOMICS_PRODUCT_NAME_MAX = 60

# Mensagens idênticas às do contrato TS. As que lá são funções aqui são
# templates com `{name}` (use `.format(name=...)`).
LEAD_ECONOMICS_MESSAGES: Dict[str, str] = {
    "invalidShape": "O cadastro da economia do lead está em um formato inválido.",
    "noProducts": "Cadastre ao menos um produto.",
    "tooManyProducts": f"Cadastre no máximo {LEAD_ECONOMICS_MAX_PRODUCTS} produtos.",
    "noBands": "Cadastre ao menos uma faixa de nota.",
    "productNameMissing": "Dê um nome a cada produto.",
    "productNameTooLong": f"O nome do produto pode ter no máximo {LEAD_ECONOMICS_PRODUCT_NAME_MAX} caracteres.",
    "productNameDuplicate": 'Dois produtos com o nome "{name}".',
    "ticket": 'O ticket de "{name}" precisa ser maior que zero.',
    "contributionMargin": 'Quanto sobra de cada venda de "{name}" precisa ser maior que 0% e no máximo 100%.',
    "targetMargin": 'A margem desejada de "{name}" precisa ser de 0% a menos de 100%.',
    "targetNotBelowContribution": (
        'Nenhum lead de "{name}" se paga: a margem desejada precisa ser menor do que o que sobra de cada venda.'
    ),
    "firstBandHasMin": "A primeira faixa não tem nota mínima.",
    "bandMinMissing": "Toda faixa depois da primeira precisa de uma nota de corte.",
    "bandMinNotIncreasing": "As notas de corte precisam ser crescentes, sem repetir.",
    "bandProductMissing": "Toda faixa precisa apontar para um produto cadastrado.",
    "bandConversion": "A conversão de cada faixa precisa estar entre 0% e 100%.",
    "packSpendShare": (
        "A parte do investimento em tráfego que este pack representa precisa ser maior que 0% e no máximo 100%."
    ),
    "adTax": "O imposto sobre o anúncio precisa ser de 0% a 100%.",
    "salesCoverage": "A parte das vendas com leadscore precisa ser maior que 0% e no máximo 100%.",
    # Vigências (D33). `{n}`: posição na tela, a primeira (sem data) é a 1; `{date}`: DD/MM/AAAA.
    "periodStart": "A vigência {n} precisa de uma data de início válida.",
    "periodStartNotIncreasing": "A vigência a partir de {date} precisa começar depois da anterior, sem repetir o dia.",
    "inPeriodDated": "Na vigência a partir de {date}: {message}",
    "inPeriodNumbered": "Na vigência {n}: {message}",
}

# `AAAA-MM-DD` com ano de 1000 em diante (espelho de `isIsoDate`). `[0-9]` e não `\d`:
# o `\d` do Python casa dígitos de qualquer alfabeto; o do JS, só os ASCII.
_ISO_DATE = re.compile(r"([1-9][0-9]{3})-([0-9]{2})-([0-9]{2})")

# Espaço em branco do JS (`trim()` e `\s`): WhiteSpace + LineTerminator da spec,
# com a categoria Zs expandida. Diferente do `str.isspace()` do Python, que
# inclui U+001C–U+001F e U+0085 e não inclui U+FEFF.
_JS_WHITESPACE = "".join(
    chr(code)
    for code in (
        0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0xA0, 0x1680,
        *range(0x2000, 0x200B),
        0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF,
    )
)
_JS_WHITESPACE_RUN = re.compile("[" + re.escape(_JS_WHITESPACE) + "]+")

# Controle C0 e DEL: o Postgres recusa U+0000 dentro de jsonb ("unsupported
# Unicode escape sequence") e o PATCH inteiro caía com 500 — levando junto o
# corte de MQL do mesmo save. Os outros controles não têm lugar num nome e seguem
# o mesmo caminho: viram espaço e colapsam com os vizinhos. Espelho de
# `CONTROL_CHARS` (TS).
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
# Surrogate sem par (o JSON "\ud800" sozinho): o Postgres também recusa. O par
# válido casa inteiro na primeira alternativa e fica. Espelho de `SURROGATES` (TS).
_SURROGATES = re.compile(r"[\ud800-\udbff][\udc00-\udfff]|[\ud800-\udfff]")

# Acima disto o `JSON.parse` do navegador já não representa todo inteiro.
_JS_MAX_SAFE_INTEGER = 2 ** 53

_NAN = float("nan")


def _js_trim(value: str) -> str:
    return value.strip(_JS_WHITESPACE)


def _collapse_spaces(value: str) -> str:
    """`trim()` + `replace(/\\s+/g, " ")` do JS."""
    return _JS_WHITESPACE_RUN.sub(" ", _js_trim(value))


def _js_length(value: str) -> int:
    """`.length` do JS: unidades UTF-16 (emoji fora do BMP conta 2)."""
    return len(value.encode("utf-16-le", "surrogatepass")) // 2


def _sanitize_text(value: str) -> str:
    """Limpa id e nome ANTES de aparar/colapsar (espelho de `sanitizeText`)."""
    value = _CONTROL_CHARS.sub(" ", value)
    value = _SURROGATES.sub(lambda m: m.group(0) if len(m.group(0)) == 2 else "", value)
    # Par que sobreviveu como dois code points (string montada no próprio Python;
    # o json.loads já os junta) vira o caractere de verdade: o canônico sai
    # sempre codificável em UTF-8.
    return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le")


def _to_finite(raw: Any) -> float:
    """Só número finito; string, bool e o resto viram NaN (espelho de `toFinite`).

    Devolve o PRÓPRIO valor (int continua int) para o documento canônico não
    trocar 3000 por 3000.0. Int grande demais para float é Infinity no JS.

    Int acima de 2^53 vira float: o Python compara exato, o navegador lê o double
    mais próximo. Sem isto, os cortes 9007199254740992 e 9007199254740993 eram
    "crescentes" aqui e iguais no JS — o backend gravava um cadastro que o
    `normalizeLeadEconomics` da tela descartava. O canônico guarda o double que o
    JS vai ler.
    """
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return _NAN
    try:
        if not math.isfinite(float(raw)):
            return _NAN
    except OverflowError:
        return _NAN
    if isinstance(raw, int) and abs(raw) > _JS_MAX_SAFE_INTEGER:
        return float(raw)
    return raw


def _is_finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def product_name_key(name: str) -> str:
    """Chave de comparação de nomes: caixa e espaços não distinguem produtos."""
    return _collapse_spaces(name).lower()


def validate_lead_economics(raw: Any) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Cadastro cru → (documento canônico, []) ou (None, erros em ordem estável).

    O documento canônico tem só as chaves conhecidas, nome aparado e com espaços
    colapsados, ids aparados, sem controle nem surrogate solto. Espelho exato de
    `validateLeadEconomics` (TS).

    Custo: linear no tamanho do documento, que aqui não tem teto — a rota corta
    produtos e faixas em excesso antes de chamar (ver `update_pack_judgment`).
    """
    return _check_lead_economics(raw, "write")


def normalize_lead_economics(raw: Any) -> Optional[Dict[str, Any]]:
    """Cadastro gravado → documento canônico, ou None (não configurado). Espelho de
    `normalizeLeadEconomics`: leitura TOLERANTE, sem as regras de nome (ver lá o porquê)."""
    if raw is None:
        return None
    return _check_lead_economics(raw, "read")[0]


def _check_lead_economics(raw: Any, mode: str) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    M = LEAD_ECONOMICS_MESSAGES
    errors: List[str] = []
    # Dedupe por texto exato num set ao lado da lista (o `seen` do contrato):
    # `message not in errors` era O(n) por mensagem, e produto sem nome gera
    # mensagem única ("produto 1", "produto 2"...) — 20 mil produtos vazios eram
    # 14 s de CPU num worker. A lista continua dando a ordem.
    seen: set = set()

    def push(message: str) -> None:
        if message not in seen:
            seen.add(message)
            errors.append(message)

    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get("products"), list)
        or not isinstance(raw.get("bands"), list)
    ):
        return None, [M["invalidShape"]]

    # Produtos
    raw_products: List[Any] = raw["products"]
    if len(raw_products) == 0:
        push(M["noProducts"])
    if len(raw_products) > LEAD_ECONOMICS_MAX_PRODUCTS:
        push(M["tooManyProducts"])

    products: List[Dict[str, Any]] = []
    product_ids: set = set()
    name_keys: set = set()

    for index, item in enumerate(raw_products):
        if not isinstance(item, dict):
            push(M["invalidShape"])
            continue

        raw_id = item.get("id")
        product_id = _js_trim(_sanitize_text(raw_id)) if isinstance(raw_id, str) else ""
        if not product_id or _js_length(product_id) > LEAD_ECONOMICS_PRODUCT_ID_MAX or product_id in product_ids:
            push(M["invalidShape"])
        else:
            product_ids.add(product_id)

        raw_name = item.get("name")
        name = _collapse_spaces(_sanitize_text(raw_name)) if isinstance(raw_name, str) else ""
        display_name = name or f"produto {index + 1}"
        if mode == "write":
            if not name:
                push(M["productNameMissing"])
            elif _js_length(name) > LEAD_ECONOMICS_PRODUCT_NAME_MAX:
                push(M["productNameTooLong"])
            else:
                key = product_name_key(name)
                if key in name_keys:
                    push(M["productNameDuplicate"].format(name=name))
                name_keys.add(key)

        ticket = _to_finite(item.get("ticket"))
        if not (ticket > 0):
            push(M["ticket"].format(name=display_name))

        contribution = _to_finite(item.get("contribution_margin"))
        contribution_ok = 0 < contribution <= 1
        if not contribution_ok:
            push(M["contributionMargin"].format(name=display_name))

        target = _to_finite(item.get("target_margin"))
        target_ok = 0 <= target < 1
        if not target_ok:
            push(M["targetMargin"].format(name=display_name))

        # Só compara quando os dois são válidos: senão a mensagem repetiria o mesmo erro.
        if contribution_ok and target_ok and target >= contribution:
            push(M["targetNotBelowContribution"].format(name=display_name))

        products.append({
            "id": product_id,
            "name": name,
            "ticket": ticket,
            "contribution_margin": contribution,
            "target_margin": target,
        })

    # Faixas (da primeira vigência)
    bands = _check_bands(raw["bands"], product_ids, push)

    # Vigências seguintes (D33): ausente ou null = nenhuma (cadastros de antes).
    periods: List[Dict[str, Any]] = []
    raw_periods = raw.get("periods")
    if raw_periods is not None:
        if not isinstance(raw_periods, list):
            push(M["invalidShape"])
        else:
            # Último início VÁLIDO visto — a mesma postura do `previous_min` das faixas.
            previous_start: Optional[str] = None
            for item in raw_periods:
                n = len(periods) + 2
                if not isinstance(item, dict) or not isinstance(item.get("bands"), list):
                    push(M["invalidShape"])
                    # A posição conta mesmo assim (espelho do contrato).
                    periods.append({"start": "", "bands": []})
                    continue
                raw_start = item.get("start")
                start = raw_start if isinstance(raw_start, str) and _is_iso_date(raw_start) else ""
                if not start:
                    push(M["periodStart"].format(n=n))
                else:
                    if previous_start is not None and not (start > previous_start):
                        push(M["periodStartNotIncreasing"].format(date=_format_period_start(start)))
                    previous_start = start

                def push_in_period(message: str, n: int = n, start: str = start) -> None:
                    push(_in_period(n, start, message))

                periods.append({"start": start, "bands": _check_bands(item["bands"], product_ids, push_in_period)})

    # Ajustes do cálculo (D32): ausente ou null vale o padrão (cadastros de antes).
    def adjustment(key: str, default: Any) -> Any:
        return default if raw.get(key) is None else _to_finite(raw.get(key))

    pack_spend_share = adjustment("pack_spend_share", 1)
    if not (0 < pack_spend_share <= 1):
        push(M["packSpendShare"])
    ad_tax = adjustment("ad_tax", 0)
    if not (0 <= ad_tax <= 1):
        push(M["adTax"])
    sales_coverage = adjustment("sales_coverage", 1)
    if not (0 < sales_coverage <= 1):
        push(M["salesCoverage"])

    if errors:
        return None, errors
    # Ajuste no padrão fica fora do canônico (espelho do contrato).
    document: Dict[str, Any] = {"products": products, "bands": bands}
    # Mesma regra para as vigências: uma só é o documento de antes da D33.
    if periods:
        document["periods"] = periods
    if pack_spend_share != 1:
        document["pack_spend_share"] = pack_spend_share
    if ad_tax != 0:
        document["ad_tax"] = ad_tax
    if sales_coverage != 1:
        document["sales_coverage"] = sales_coverage
    return document, []


def _check_bands(raw_bands: List[Any], product_ids: set, push: Any) -> List[Dict[str, Any]]:
    """Uma lista de faixas (espelho de `checkBands`): a da primeira vigência e a de cada vigência seguinte."""
    M = LEAD_ECONOMICS_MESSAGES
    if len(raw_bands) == 0:
        push(M["noBands"])

    bands: List[Dict[str, Any]] = []
    # Última nota de corte VÁLIDA vista. Uma nota inválida no meio não a apaga;
    # uma fora de ordem a substitui (é o que o contrato faz).
    previous_min: Optional[float] = None

    for index, item in enumerate(raw_bands):
        if not isinstance(item, dict):
            push(M["invalidShape"])
            continue

        band_min: Optional[float] = None
        if index == 0:
            # JS: `item.min !== null && item.min !== undefined`.
            if item.get("min") is not None:
                push(M["firstBandHasMin"])
        else:
            parsed = _to_finite(item.get("min"))
            if not _is_finite(parsed):
                push(M["bandMinMissing"])
            else:
                if previous_min is not None and not (parsed > previous_min):
                    push(M["bandMinNotIncreasing"])
                band_min = parsed
                previous_min = parsed

        # A referência passa pela mesma limpeza do id do produto: senão um id com
        # controle viraria "p 1" no produto e continuaria com o controle na faixa.
        raw_product = item.get("product")
        product = _js_trim(_sanitize_text(raw_product)) if isinstance(raw_product, str) else ""
        if not product or product not in product_ids:
            push(M["bandProductMissing"])

        conversion = _to_finite(item.get("conversion"))
        if not (0 <= conversion <= 1):
            push(M["bandConversion"])

        bands.append({"min": band_min, "product": product, "conversion": conversion})

    return bands


def _is_iso_date(value: str) -> bool:
    """Dia que existe no calendário, no formato `AAAA-MM-DD` (espelho de `isIsoDate`)."""
    match = _ISO_DATE.fullmatch(value)
    if not match:
        return False
    try:
        date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return False
    return True


def _format_period_start(start: str) -> str:
    """`AAAA-MM-DD` → `DD/MM/AAAA` por fatia de texto (espelho de `formatPeriodStart`)."""
    return f"{start[8:10]}/{start[5:7]}/{start[0:4]}"


def _in_period(n: int, start: str, message: str) -> str:
    """Erro de faixa dentro de uma vigência seguinte, com a vigência na frente (espelho de `inPeriod`)."""
    lowered = message[:1].lower() + message[1:]
    if start:
        return LEAD_ECONOMICS_MESSAGES["inPeriodDated"].format(date=_format_period_start(start), message=lowered)
    return LEAD_ECONOMICS_MESSAGES["inPeriodNumbered"].format(n=n, message=lowered)


# ══ A conta (espelho de leadEconomics.ts, "A conta por anúncio" em diante) ═════
#
# Mesmos números da tela, bit a bit: mesmas operações de ponto flutuante na MESMA
# ordem (faixas na ordem do cadastro, vigências na ordem, linhas na ordem). As
# contagens de lead são inteiras, então a ordem delas não importa. Resultados em
# dict snake_case; `band["product"]` é o dict do produto do cadastro.

LEAD_ECONOMICS_MIN_SAMPLE = 20
# Folga da igualdade margem = meta (espelho de LEAD_ECONOMICS_TOLERANCE).
LEAD_ECONOMICS_TOLERANCE = 1e-9

_JS_DECIMAL = re.compile(r"[+-]?(?:(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|Infinity)")
_JS_RADIX = re.compile(r"0([xXoObB])([0-9a-zA-Z]+)")
_RADIX_BASE = {"x": 16, "o": 8, "b": 2}
_TRECHO_KEY = re.compile(r"0|[1-9][0-9]*")


def _js_number(raw: Any) -> float:
    """`Number(raw)` do JS para valores vindos de JSON (`float("1_000")` e `float("inf")` não valem lá)."""
    if raw is None:
        return 0.0
    if isinstance(raw, bool):
        return 1.0 if raw else 0.0
    if isinstance(raw, (int, float)):
        try:
            return float(raw)
        except OverflowError:
            return math.inf if raw > 0 else -math.inf
    if isinstance(raw, str):
        text = _js_trim(raw)
        if text == "":
            return 0.0
        if _JS_DECIMAL.fullmatch(text):
            return float(text)
        match = _JS_RADIX.fullmatch(text)
        if match:
            try:
                return float(int(match.group(2), _RADIX_BASE[match.group(1).lower()]))
            except ValueError:
                return _NAN
            except OverflowError:
                return math.inf
        return _NAN
    if isinstance(raw, list):
        # shortcut: só [] e [escalar]; array com 2+ itens vira "a,b" e é NaN no JS também.
        if not raw:
            return 0.0
        item = raw[0]
        if len(raw) == 1 and (item is None or (isinstance(item, (int, float, str)) and not isinstance(item, bool))):
            return _js_number(item)  # String([null]) é "" → 0, igual a Number(null)
        return _NAN
    return _NAN


def _js_falsy(value: Any) -> bool:
    """`!value` do JS: [] e {} são verdadeiros lá (no Python são falsos)."""
    if value is None or value is False or value == "":
        return True
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 0 or math.isnan(value)
    return False


def _js_trunc_qty(raw: Any) -> Optional[int]:
    """`Math.trunc(Number(raw))` quando finito, senão None."""
    qty = _js_number(raw)
    return int(qty) if math.isfinite(qty) else None


def _add_leadscore_counts(into: Dict[float, int], raw: Any) -> None:
    """Espelho de `addLeadscoreCounts`: array cru (`Number(v || 0)`) ou histograma `{nota: qtd}`."""
    if isinstance(raw, list):
        for v in raw:
            score = 0.0 if _js_falsy(v) else _js_number(v)
            if math.isfinite(score):
                into[score] = into.get(score, 0) + 1
        return
    if isinstance(raw, dict):
        for key, qty_raw in raw.items():
            score = _js_number(key)
            qty = _js_trunc_qty(qty_raw)
            if math.isfinite(score) and qty is not None and qty > 0:
                into[score] = into.get(score, 0) + qty


def count_leadscores(raw: Any) -> Dict[float, int]:
    counts: Dict[float, int] = {}
    _add_leadscore_counts(counts, raw)
    return counts


def lead_economics_value_factor(config: Dict[str, Any]) -> float:
    """Os ajustes (D32) num fator: fatia do pack ÷ (cobertura × (1 + imposto))."""
    share = config.get("pack_spend_share")
    coverage = config.get("sales_coverage")
    tax = config.get("ad_tax")
    return (1 if share is None else share) / ((1 if coverage is None else coverage) * (1 + (0 if tax is None else tax)))


def _find_product(config: Dict[str, Any], product_id: str) -> Optional[Dict[str, Any]]:
    return next((p for p in config["products"] if p["id"] == product_id), None)


def lead_economics_semantic_key(config: Dict[str, Any]) -> tuple:
    """O que a conta ENXERGA num cadastro (D16/D20): sem id/nome/ordem de produto, nem
    produto de faixa com conversão 0. Igualdade de tupla = igualdade do JSON do contrato."""
    def bands_key(bands: List[Dict[str, Any]]) -> tuple:
        out = []
        for band in bands:
            product = None if band["conversion"] == 0 else _find_product(config, band["product"])
            out.append((
                band["min"],
                band["conversion"],
                product["ticket"] if product else None,
                product["contribution_margin"] if product else None,
                product["target_margin"] if product else None,
            ))
        return tuple(out)

    key: tuple = (lead_economics_value_factor(config), bands_key(config["bands"]))
    if config.get("periods"):
        key += (tuple((p["start"], bands_key(p["bands"])) for p in config["periods"]),)
    return key


def _find_band_index(bands: List[Dict[str, Any]], score: float) -> int:
    for i in range(len(bands) - 1, 0, -1):
        band_min = bands[i]["min"]
        if band_min is not None and score >= band_min:
            return i
    return 0


def _compute_from_score_counts(
    counts: Dict[float, int],
    spend: Optional[float],
    config: Dict[str, Any],
    config_bands: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """O núcleo (espelho de `computeFromScoreCounts`)."""
    if config_bands is None:
        config_bands = config["bands"]
    if not config_bands:
        return None

    band_leads = [0] * len(config_bands)
    leads_scored = 0
    for score, qty in counts.items():
        band_leads[_find_band_index(config_bands, score)] += qty
        leads_scored += qty
    if leads_scored <= 0:
        return None

    bands: List[Dict[str, Any]] = []
    revenue_per_lead = 0.0
    contribution_per_lead = 0.0
    cpl_ceiling = 0.0
    target_per_lead = 0.0
    factor = lead_economics_value_factor(config)

    for index, band in enumerate(config_bands):
        product = _find_product(config, band["product"])
        if product is None:
            return None
        leads = band_leads[index]
        share = leads / leads_scored
        band_revenue = band["conversion"] * product["ticket"] * factor
        band_contribution = band_revenue * product["contribution_margin"]
        band_ceiling = band_revenue * (product["contribution_margin"] - product["target_margin"])

        revenue_per_lead += share * band_revenue
        contribution_per_lead += share * band_contribution
        cpl_ceiling += share * band_ceiling
        target_per_lead += share * band_revenue * product["target_margin"]

        bands.append({
            "index": index,
            "min": band["min"],
            "max": config_bands[index + 1]["min"] if index + 1 < len(config_bands) else None,
            "product": product,
            "conversion": band["conversion"],
            "leads": leads,
            "share": share,
            "revenue_per_lead": band_revenue,
            "contribution_per_lead": band_contribution,
            "ceiling_per_lead": band_ceiling,
        })

    cpl_actual = None if spend is None else spend / leads_scored
    has_revenue = revenue_per_lead > 0
    return {
        "leads_scored": leads_scored,
        "bands": bands,
        "revenue_per_lead": revenue_per_lead,
        "contribution_per_lead": contribution_per_lead,
        "cpl_ceiling": cpl_ceiling,
        "cpl_actual": cpl_actual,
        "margin": (contribution_per_lead - cpl_actual) / revenue_per_lead if has_revenue and cpl_actual is not None else None,
        "target_margin": target_per_lead / revenue_per_lead if has_revenue else None,
        "low_sample": leads_scored < LEAD_ECONOMICS_MIN_SAMPLE,
        "periods": None,
    }


def _split_cut_set(split: Any) -> Optional[set]:
    """Os cortes como conjunto, ou None quando os trechos estão fora da forma (espelho de `splitCutSet`)."""
    if not isinstance(split, dict):
        return None
    cuts, histograms = split.get("cuts"), split.get("histograms")
    if not isinstance(cuts, list) or not isinstance(histograms, (dict, list)):
        return None
    # shortcut: cortes que não são texto são recusados (o JS os compararia); quem monta os cortes é a própria consulta, sempre datas ISO.
    if not all(isinstance(c, str) for c in cuts):
        return None
    if any(not (cuts[i] > cuts[i - 1]) for i in range(1, len(cuts))):
        return None
    if not all(_TRECHO_KEY.fullmatch(k) and int(k) <= len(cuts) for k in _histogram_keys(histograms)):
        return None
    return set(cuts)


def _histogram_items(histograms: Any) -> List[Tuple[str, Any]]:
    # Array é objeto no JS: as chaves são os índices.
    return [(str(i), v) for i, v in enumerate(histograms)] if isinstance(histograms, list) else list(histograms.items())


def _histogram_keys(histograms: Any) -> List[str]:
    return [k for k, _ in _histogram_items(histograms)]


def _period_counts_from_split(split: Dict[str, Any], config: Dict[str, Any]) -> Optional[List[Dict[float, int]]]:
    cut_set = _split_cut_set(split)
    if cut_set is None:
        return None
    cuts = split["cuts"]
    starts = [p["start"] for p in config.get("periods") or []]
    if not all(s in cut_set for s in starts):
        return None
    counts: List[Dict[float, int]] = [{} for _ in range(len(starts) + 1)]
    for key, histogram in _histogram_items(split["histograms"]):
        trecho = int(key)
        trecho_start = None if trecho == 0 else cuts[trecho - 1]
        period = 0
        if trecho_start is not None:
            while period < len(starts) and starts[period] <= trecho_start:
                period += 1
        _add_leadscore_counts(counts[period], histogram)
    return counts


def _compute_from_period_counts(
    period_counts: List[Dict[float, int]], spend: Optional[float], config: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """Vigências (D33): cada uma com as suas faixas, total ponderado pelos leads com nota."""
    config_periods = config.get("periods") or []
    periods: List[Dict[str, Any]] = []
    leads = 0
    sum_revenue = 0.0
    sum_contribution = 0.0
    sum_ceiling = 0.0
    sum_target_revenue = 0.0
    for index, counts in enumerate(period_counts):
        if index == 0:
            bands = config["bands"]
        elif index - 1 < len(config_periods):
            bands = config_periods[index - 1]["bands"]
        else:
            return None
        result = _compute_from_score_counts(counts, None, config, bands)
        if result is None:
            continue
        periods.append({"index": index, "start": None if index == 0 else config_periods[index - 1]["start"], "result": result})
        weight = result["leads_scored"]
        leads += weight
        sum_revenue += result["revenue_per_lead"] * weight
        sum_contribution += result["contribution_per_lead"] * weight
        sum_ceiling += result["cpl_ceiling"] * weight
        sum_target_revenue += (result["target_margin"] or 0) * result["revenue_per_lead"] * weight
    if leads <= 0:
        return None

    revenue_per_lead = sum_revenue / leads
    contribution_per_lead = sum_contribution / leads
    cpl_actual = None if spend is None else spend / leads
    return {
        "leads_scored": leads,
        "bands": [],
        "revenue_per_lead": revenue_per_lead,
        "contribution_per_lead": contribution_per_lead,
        "cpl_ceiling": sum_ceiling / leads,
        "cpl_actual": cpl_actual,
        "margin": (contribution_per_lead - cpl_actual) / revenue_per_lead if revenue_per_lead > 0 and cpl_actual is not None else None,
        "target_margin": sum_target_revenue / sum_revenue if sum_revenue > 0 else None,
        "low_sample": leads < LEAD_ECONOMICS_MIN_SAMPLE,
        "periods": periods,
    }


def _has_periods(config: Dict[str, Any]) -> bool:
    return bool(config.get("periods"))


def compute_lead_economics(
    spend: Optional[float], leadscore_raw: Any, leadscore_by_period: Optional[Dict[str, Any]], config: Optional[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """CPL Max e margem de uma linha (espelho de `computeLeadEconomics`). None = indisponível, nunca zero."""
    if not config:
        return None
    with_periods = _has_periods(config)
    if with_periods:
        source = leadscore_by_period.get("histograms") if isinstance(leadscore_by_period, dict) else None
    else:
        source = leadscore_raw
    if not isinstance(source, (dict, list)):
        return None
    spend = spend if _is_finite(spend) else None
    if with_periods:
        period_counts = _period_counts_from_split(leadscore_by_period, config)  # type: ignore[arg-type]
        return _compute_from_period_counts(period_counts, spend, config) if period_counts is not None else None
    return _compute_from_score_counts(count_leadscores(leadscore_raw), spend, config)


def _resolve_from_pack_ids(pack_ids: List[Any], by_pack: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not pack_ids:
        return None, "no-economics"
    first: Optional[Dict[str, Any]] = None
    first_key: Optional[tuple] = None
    for pack_id in pack_ids:
        config = by_pack.get(str(pack_id))
        if not config:
            return None, "no-economics"
        key = lead_economics_semantic_key(config)
        if first is None:
            first, first_key = config, key
        elif key != first_key:
            return None, "mixed-economics"
    return first, None


def resolve_row_lead_economics(pack_ids: Any, by_pack: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """(cadastro, None) ou (None, motivo) — D27. Linha sem `pack_ids` se resolve contra todos os packs."""
    if not isinstance(pack_ids, list) or not pack_ids:
        return _resolve_from_pack_ids(list(by_pack.keys()), by_pack)
    return _resolve_from_pack_ids(pack_ids, by_pack)


def row_spend(spend: Any) -> Optional[float]:
    # Pelo `_js_number`: int gigante vira o double que o JS lê (Infinity → None), sem estourar.
    if isinstance(spend, bool) or not isinstance(spend, (int, float, str)) or (isinstance(spend, str) and _js_trim(spend) == ""):
        return None
    n = _js_number(spend)
    return n if math.isfinite(n) else None


def _row_leadscore_raw(row: Dict[str, Any]) -> Any:
    hist = row.get("leadscore_histogram")
    return hist if hist is not None else row.get("leadscore_values")


def _split_status(row: Dict[str, Any], config: Dict[str, Any]) -> str:
    if not _has_periods(config):
        return "ok"
    split = row.get("leadscore_by_period")
    cuts = _split_cut_set(split) if split else None
    if cuts is None:
        return "missing"
    return "ok" if all(p["start"] in cuts for p in config["periods"]) else "stale"


def _compute_row(row: Dict[str, Any], spend: Optional[float], config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return compute_lead_economics(spend, _row_leadscore_raw(row), row.get("leadscore_by_period"), config)


def get_row_lead_economics(row: Dict[str, Any], by_pack: Dict[str, Any]) -> Dict[str, Any]:
    """`{"result", "config"}` ou `{"unavailable": motivo}` (espelho de `getRowLeadEconomics`).

    Motivos: no-economics, mixed-economics, no-scored-leads, no-period-split, period-split-stale.
    `by_pack`: pack → cadastro JÁ normalizado (`normalize_lead_economics`) ou None.
    """
    config, unavailable = resolve_row_lead_economics(row.get("pack_ids"), by_pack)
    if unavailable:
        return {"unavailable": unavailable}
    split = _split_status(row, config)  # type: ignore[arg-type]
    if split != "ok":
        return {"unavailable": "no-period-split" if split == "missing" else "period-split-stale"}
    result = _compute_row(row, row_spend(row.get("spend")), config)  # type: ignore[arg-type]
    if result is None:
        return {"unavailable": "no-scored-leads"}
    return {"result": result, "config": config}


def lead_margin_status(margin: Optional[float], target_margin: Optional[float]) -> Optional[str]:
    """on_target / below_target / loss, com a folga da cor da célula; None = sem margem."""
    if margin is None or not math.isfinite(margin):
        return None
    if margin < -LEAD_ECONOMICS_TOLERANCE:
        return "loss"
    if target_margin is not None and math.isfinite(target_margin) and margin >= target_margin - LEAD_ECONOMICS_TOLERANCE:
        return "on_target"
    return "below_target"


def _has_any_scored_lead(raw: Any) -> bool:
    if isinstance(raw, list):
        return len(raw) > 0
    if isinstance(raw, dict):
        # Math.trunc(x) > 0 ⇔ x >= 1 (NaN não passa; Infinity passa, como no JS).
        return any(_js_number(v) >= 1 for v in raw.values())
    return False


def aggregate_rows_lead_economics(rows: List[Dict[str, Any]], by_pack: Dict[str, Any]) -> Dict[str, Any]:
    """Linha de média (D27): cada linha com o PRÓPRIO cadastro, ponderada pelos leads com nota.
    Espelho de `aggregateRowsLeadEconomics`."""
    leads = 0
    sum_revenue = sum_contribution = sum_ceiling = sum_target_revenue = 0.0
    spend_total = 0.0
    has_spend = False
    excluded_mixed = excluded_no_economics = excluded_no_period_split = 0
    rows_with_margin = rows_below_target = 0

    for row in rows:
        config, unavailable = resolve_row_lead_economics(row.get("pack_ids"), by_pack)
        spend = row_spend(row.get("spend"))
        raw = _row_leadscore_raw(row)

        no_split = not unavailable and _split_status(row, config) != "ok"  # type: ignore[arg-type]
        if unavailable or no_split:
            if _has_any_scored_lead(raw) or (spend is not None and spend != 0):
                if no_split:
                    excluded_no_period_split += 1
                elif unavailable == "mixed-economics":
                    excluded_mixed += 1
                else:
                    excluded_no_economics += 1
            continue

        if spend is not None:
            spend_total += spend
            has_spend = True

        result = _compute_row(row, spend, config)  # type: ignore[arg-type]
        if result is None:
            continue
        weight = result["leads_scored"]
        leads += weight
        sum_revenue += result["revenue_per_lead"] * weight
        sum_contribution += result["contribution_per_lead"] * weight
        sum_ceiling += result["cpl_ceiling"] * weight
        sum_target_revenue += (result["target_margin"] or 0) * result["revenue_per_lead"] * weight

        if result["margin"] is not None:
            rows_with_margin += 1
            if lead_margin_status(result["margin"], result["target_margin"]) != "on_target":
                rows_below_target += 1

    summary: Dict[str, Any] = {
        "aggregate": None,
        "excluded_mixed": excluded_mixed,
        "excluded_no_economics": excluded_no_economics,
        "excluded_no_period_split": excluded_no_period_split,
        "rows_with_margin": rows_with_margin,
        "rows_below_target": rows_below_target,
    }
    if leads == 0:
        return summary
    revenue_per_lead = sum_revenue / leads
    contribution_per_lead = sum_contribution / leads
    cpl_actual = spend_total / leads if has_spend else None
    summary["aggregate"] = {
        "leads_scored": leads,
        "revenue_per_lead": revenue_per_lead,
        "contribution_per_lead": contribution_per_lead,
        "cpl_ceiling": sum_ceiling / leads,
        "cpl_actual": cpl_actual,
        "margin": (contribution_per_lead - cpl_actual) / revenue_per_lead if revenue_per_lead > 0 and cpl_actual is not None else None,
        "target_margin": sum_target_revenue / sum_revenue if sum_revenue > 0 else None,
        "low_sample": leads < LEAD_ECONOMICS_MIN_SAMPLE,
    }
    return summary
