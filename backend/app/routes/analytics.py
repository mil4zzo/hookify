from __future__ import annotations

from typing import Annotated, Any, Dict, List, Optional, Literal, Set, Tuple
from datetime import date, datetime, timedelta
import json
import logging
import time

from fastapi import APIRouter, HTTPException, Body, Depends, Query
from pydantic import BaseModel, Field, field_validator

from app.core.supabase_client import get_supabase_for_user, get_supabase_service
from app.core.supabase_retry import with_postgrest_retry
from app.core.db_concurrency import db_slot
from app.core.client_disconnect import ClientGone, abort_if_client_gone, cancel_db_on_disconnect
from app.core.auth import get_current_user
from fastapi.responses import JSONResponse, Response
from postgrest.exceptions import APIError
from app.core import config as _config
from app.services import supabase_repo
from app.services import entity_performance as EP
from app.services.pack_access import assert_owner_powers, assert_pack_role, resolve_entity_pack_scope, resolve_pack_roles
from app.services import pack_action_log
from app.services import folders_judgment
from app.services.lead_economics import (
    LEAD_ECONOMICS_MAX_PRODUCTS,
    LEAD_ECONOMICS_MESSAGES,
    validate_lead_economics,
)
from app.services.ad_media import resolve_media_type
from app.services.manager_columns import as_row_payload
from app.services.thumbnail_cache import build_public_storage_url, public_storage_prefix, DEFAULT_BUCKET

try:
    import httpx
except Exception:  # pragma: no cover - optional at runtime
    httpx = None  # type: ignore

try:
    import httpcore
except Exception:  # pragma: no cover - optional at runtime
    httpcore = None  # type: ignore


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/analytics", tags=["analytics"])


def _get_analytics_supabase(jwt_token: str):
    # Mesmo teto das outras leituras (20 s no banco, 25 s aqui): o Manager deixou de ter
    # exceção na 199.
    return get_supabase_for_user(jwt_token)


def _is_transient_analytics_rpc_error(error: Exception) -> bool:
    """Repetir esta RPC recuperaria alguma coisa?

    Mesma regra de `app/core/supabase_retry.py` (a tabela está lá): só repete
    quando o trabalho NÃO aconteceu. Timeout de leitura significa que o banco
    recebeu o pedido e está trabalhando — repetir não cancela a consulta
    anterior, só empilha uma cópia. Aqui isso doía o dobro: as RPCs do Manager
    são as mais pesadas do app.

    Duas armadilhas que esta versão fecha, e que a anterior tinha:
    - o marcador de texto `"Timeout"` casava com QUALQUER timeout, ReadTimeout
      incluído, antes mesmo de olhar o tipo da exceção;
    - `httpx.TimeoutException` é a classe-MÃE de ReadTimeout — listá-la trazia
      o ReadTimeout de volta por herança.
    """
    # O banco desistiu sozinho (statement timeout): repetir cai na mesma conexão
    # do pool e re-executa a mesma consulta, só dobrando a carga.
    if getattr(error, "code", None) == "57014":
        return False

    # Nome exato da classe — barra antes de qualquer heurística de texto/herança.
    if type(error).__name__ in ("ReadTimeout", "WriteTimeout", "TimeoutException"):
        return False

    text = str(error or "")
    if "57014" in text or "statement timeout" in text.lower():
        return False
    # Sem "Timeout"/"timed out" aqui: eram o caminho pelo qual o ReadTimeout
    # entrava pelo texto, sem nunca passar pela checagem de tipo abaixo.
    if any(m in text for m in ("connection reset", "temporarily unavailable", "Server disconnected")):
        return True

    transient_types: List[type] = []
    for modulo in (httpx, httpcore):
        if modulo is None:
            continue
        # Só folhas de "não aconteceu" — nunca TimeoutException nem NetworkError
        # (que é mãe de ConnectError, ReadError E WriteError, mas não de timeouts;
        # fica de fora por simetria: a lista abaixo é a intenção escrita).
        for nome in ("ConnectError", "ConnectTimeout", "PoolTimeout", "ReadError", "WriteError", "RemoteProtocolError"):
            cls = getattr(modulo, nome, None)
            if isinstance(cls, type):
                transient_types.append(cls)
    return bool(transient_types and isinstance(error, tuple(transient_types)))


def _fetch_all_paginated(sb, table_name: str, select_fields: str, filters_func, max_per_page: int = 1000) -> List[Dict[str, Any]]:
    """Busca todos os registros de uma tabela usando paginaÃ§Ã£o para contornar limite de 1000 linhas do Supabase.
    
    Args:
        sb: Cliente Supabase
        table_name: Nome da tabela
        select_fields: Campos a selecionar (ex: "id, pack_ids")
        filters_func: FunÃ§Ã£o que recebe um query builder e retorna o query com filtros aplicados
        max_per_page: MÃ¡ximo de registros por pÃ¡gina (padrÃ£o 1000, limite do Supabase)
    
    Returns:
        Lista com todos os registros encontrados
    """
    all_rows = []
    page_size = max_per_page
    offset = 0
    
    while True:
        # Corta a cauda da paginacao quando o navegador ja desligou. Uma unica
        # linha aqui cobre TODAS as telas de detalhe (elas desembocam neste laco),
        # em vez de um checkpoint por endpoint.
        # Seguro por construcao: `analytics.py` nao faz nenhuma escrita no banco
        # (verificado), entao nao ha sequencia de escrita para interromper no meio.
        abort_if_client_gone(f"paginacao:{table_name}")
        q = sb.table(table_name).select(select_fields)
        q = filters_func(q)
        q = q.range(offset, offset + page_size - 1)
        
        result = with_postgrest_retry(
            f"_fetch_all_paginated[{table_name} offset={offset}]",
            q.execute,
        )
        page_data = result.data or []

        if not page_data:
            break

        all_rows.extend(page_data)

        # Se retornou menos que page_size, chegamos ao fim
        if len(page_data) < page_size:
            break

        offset += page_size
    
    return all_rows


GroupBy = Literal["ad_id", "ad_name", "adset_id", "campaign_id"]


def _validate_iso_date(v: str) -> str:
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise ValueError("date must be YYYY-MM-DD")
    return v


# 184: teto de cortes por consulta. Uma vigência por semana em quase 20 anos; acima disto
# não é cadastro de gente, é abuso (cada corte é uma comparação por anúncio-dia no banco).
LEAD_PERIOD_STARTS_MAX = 1000


def _clean_lead_period_starts(values: Optional[List[str]]) -> Optional[List[str]]:
    """Datas de corte das vigências (migration 184): ISO, distintas e ordenadas — o que o
    `width_bucket` da função exige e o que o navegador usa para ler os trechos. Vazio = None."""
    if not values:
        return None
    if len(values) > LEAD_PERIOD_STARTS_MAX:
        raise ValueError(f"lead_period_starts aceita no maximo {LEAD_PERIOD_STARTS_MAX} datas")
    return sorted({_validate_iso_date(v) for v in values})


def _lead_period_starts_query(values: Optional[List[str]]) -> Optional[List[str]]:
    """Mesma limpeza para as rotas GET: erro vira 400, não 500."""
    try:
        return _clean_lead_period_starts(values)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class RankingsFilters(BaseModel):
    adaccount_ids: Optional[List[str]] = None
    campaign_name_contains: Optional[str] = None
    adset_name_contains: Optional[str] = None
    ad_name_contains: Optional[str] = None
    campaign_id: Optional[str] = None


class RankingsRequest(BaseModel):
    date_start: str
    date_stop: str
    group_by: GroupBy = "ad_id"
    action_type: Optional[str] = None
    order_by: Optional[str] = Field(default=None, description="hook|hold_rate|cpr|spend|ctr|connect_rate|page_conv")
    limit: int = 500
    filters: Optional[RankingsFilters] = None
    pack_ids: Optional[List[str]] = Field(default=None, description="Lista de pack IDs para filtrar mÃ©tricas. Se vazio/None, nÃ£o retorna dados.")
    include_series: bool = Field(default=True, description="Se False, omite series (sparklines) da resposta para economizar memÃ³ria/payload")
    include_leadscore: bool = Field(default=True, description="Se False, omite leadscore_values/leadscore_histogram da resposta")
    include_custom: bool = Field(
        # DEFAULT FALSE (migration 140): so agrega os histogramas das colunas vinculadas
        # da planilha quando algum pack selecionado tem vinculo. Quem nao tem, nao paga.
        default=False,
        description="Se True, cada linha traz custom_histograms ({mapping_id: {valor: qtd}}) das colunas vinculadas da planilha.",
    )
    series_window: Optional[int] = Field(default=None, description="Limitar series aos Ãºltimos N dias do range. Se None, usa range completo.")
    offset: int = Field(default=0, ge=0, description="Offset para paginaÃ§Ã£o server-side")
    # 161: "columns" = a resposta da v161 repassada como veio do banco (uma lista por
    # campo em `data_columns`); o frontend monta as linhas. "rows" (padrão) = o
    # formato antigo, para quem ainda não pede colunas (aba aberta com o JavaScript
    # de antes do deploy).
    format: Literal["rows", "columns"] = "rows"
    include_available_conversion_types: bool = Field(
        # DEFAULT FALSE de proposito (2026-08-25): calcular esta lista expande ~70 tipos
        # de conversao do jsonb linha a linha. Medido com EXPLAIN ANALYZE: +0,8 s numa
        # selecao de 3 packs e +3 a +9 s numa de 30. A lista ja existe materializada em
        # `packs.conversion_types` (union incremental no refresh), e e de la que o
        # frontend a le -- nenhum caller pede o calculo hoje.
        #
        # O default era True, e por isso Explorer e useAdPerformancePipeline pagaram
        # esse custo em silencio por meses: bastava NAO setar o campo. Com o caminho
        # caro em opt-in, esquecer passa a ser barato em vez de lento.
        default=False,
        description=(
            "Se True, a RPC calcula available_conversion_types (CARO: +0,8 s a +9 s "
            "conforme o tamanho da selecao). Prefira o metadado packs.conversion_types."
        ),
    )
    # 184: cortes das vigências da economia do lead dos packs da tela. Com eles, cada
    # linha traz `leadscore_by_period` (leads por trecho de data). None = a resposta de antes.
    lead_period_starts: Optional[List[str]] = None
    # 205: atualização cirúrgica. Anúncios (e, nas abas de conjunto/campanha, conjuntos e
    # campanhas) cujo status mudou: a resposta traz SÓ as linhas que os contêm, inteiras.
    # None = a tela toda. O teto é o do sync (_MAX_TOUCHED_IDS em facebook.py).
    touched_ids: Optional[List[Annotated[str, Field(min_length=1, max_length=64)]]] = Field(default=None, max_length=1000)

    @field_validator("date_start", "date_stop")
    @classmethod
    def validate_date(cls, v: str) -> str:
        return _validate_iso_date(v)

    @field_validator("lead_period_starts")
    @classmethod
    def validate_lead_period_starts(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        return _clean_lead_period_starts(v)


class RankingsSeriesRequest(BaseModel):
    date_start: str
    date_stop: str
    group_by: GroupBy = "ad_id"
    action_type: Optional[str] = None
    pack_ids: Optional[List[str]] = Field(default=None, description="Lista de pack IDs para filtrar mÃ©tricas.")
    filters: Optional[RankingsFilters] = None
    group_keys: List[str] = Field(default_factory=list, description="Chaves dos grupos para retornar sÃ©ries.")
    window: int = Field(default=5, ge=1, le=30, description="Janela da sÃ©rie em dias.")

    @field_validator("date_start", "date_stop")
    @classmethod
    def validate_date(cls, v: str) -> str:
        return _validate_iso_date(v)


class RankingsRetentionRequest(BaseModel):
    date_start: str
    date_stop: str
    group_by: GroupBy = "ad_id"
    pack_ids: Optional[List[str]] = Field(default=None, description="Lista de pack IDs para filtrar mÃ©tricas.")
    filters: Optional[RankingsFilters] = None
    group_key: str = Field(..., description="Chave do grupo para calcular curva de retenÃ§Ã£o.")

    @field_validator("date_start", "date_stop")
    @classmethod
    def validate_date(cls, v: str) -> str:
        return _validate_iso_date(v)


class DeletePackRequest(BaseModel):
    ad_ids: Optional[List[str]] = Field(default=None, description="Fallback opcional para packs antigos sem ad_ids salvos (geralmente nÃ£o necessÃ¡rio)")


class UpdatePackAutoRefreshRequest(BaseModel):
    auto_refresh: bool = Field(..., description="Valor booleano para ativar/desativar auto_refresh")


class UpdatePackNameRequest(BaseModel):
    name: str = Field(..., description="Novo nome do pack", min_length=1)


class UpdatePackJudgmentRequest(BaseModel):
    """Criterio de julgamento do pack. Campo ausente = nao mexe; null = nao definido.

    So os campos INERENTES ao pack entram aqui. `diagnostic_cost_metric` e
    `validation_criteria` sao controles de visualizacao e vivem em
    `user_preferences` — nao tem override por pack.
    """

    mql_leadscore_min: Optional[float] = Field(
        default=None, description="Leadscore minimo para MQL neste pack. null = nao definido (MQL/CPMQL indisponiveis)."
    )
    target_cpr: Optional[Dict[str, float]] = Field(
        default=None, description="CPR alvo por action_type neste pack. null = sem meta definida."
    )
    # Any de proposito: a forma e validada por services/lead_economics.py, espelho
    # do contrato do frontend com as MESMAS mensagens. Um modelo Pydantic aqui
    # responderia 422 com mensagens proprias e a tela nao teria o que mostrar.
    lead_economics: Optional[Any] = Field(
        default=None,
        description=(
            "Economia do lead do pack (migration 179): {products: [...], bands: [...]}. "
            "null = nao configurado (Teto de CPL e Margem indisponiveis). "
            "Validado em services/lead_economics.py; grava-se o documento canonico."
        ),
    )

    model_config = {"extra": "forbid"}


class BulkPackJudgmentRequest(BaseModel):
    """Os MESMOS criterios aplicados a N packs. Campo ausente = nao mexe em nenhum.

    `target_cpr` aqui e um PATCH por evento, nao o mapa inteiro: `{evento: valor}`
    define, `{evento: null}` remove, e os eventos nao citados ficam como estao em
    cada pack. Os packs nao tem os mesmos eventos de conversao — mandar o mapa
    inteiro apagaria a meta dos eventos que so alguns tem. `target_cpr: null`
    limpa todas as metas de todos os packs.
    """

    pack_ids: List[str] = Field(..., description="Packs que recebem os criterios (dono ou editor em cada um).")
    mql_leadscore_min: Optional[float] = Field(default=None, description="Corte de MQL para todos; null limpa.")
    target_cpr: Optional[Dict[str, Optional[float]]] = Field(
        default=None, description="Patch por evento: valor define, null remove; null no topo limpa tudo."
    )
    lead_economics: Optional[Any] = Field(default=None, description="Economia do lead para todos; null apaga.")
    folder_id: Optional[str] = Field(
        default=None,
        description="Acao no menu de uma pasta: ela tambem guarda o criterio para os packs que entrarem depois.",
    )

    model_config = {"extra": "forbid"}


BULK_JUDGMENT_MAX_PACKS = 200


def _validate_judgment_fields(fields: Dict[str, Any], *, target_removal: bool = False) -> Dict[str, Any]:
    """Regras do criterio de julgamento, compartilhadas pelo PATCH de um pack e pela acao em massa.

    So as chaves PRESENTES sao validadas (campo ausente = nao mexe). Devolve `fields`
    com `lead_economics` trocado pelo documento CANONICO do validador — o banco so
    garante "null ou objeto" (D8), entao o JSON cru do cliente nunca e gravado.

    `target_removal`: na acao em massa `target_cpr` e um patch por evento, e `null`
    num evento significa "remova a meta". No PATCH de um pack o mapa e inteiro e
    `null` num evento e erro (remove-se a chave).
    """
    mql = fields.get("mql_leadscore_min")
    if "mql_leadscore_min" in fields and mql is not None and mql < 0:
        raise HTTPException(status_code=400, detail="mql_leadscore_min deve ser >= 0")

    target = fields.get("target_cpr")
    if "target_cpr" in fields and target is not None:
        for action_type, value in target.items():
            if value is None and target_removal:
                continue
            if value is None or value <= 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"target_cpr['{action_type}'] deve ser > 0 (remova a chave para limpar)",
                )

    # Economia do lead: o banco so garante "null ou objeto" (D8), entao nunca
    # se grava o JSON cru do cliente — so o documento canonico do validador
    # (chaves conhecidas, nomes aparados). null segue limpando.
    if "lead_economics" in fields and fields["lead_economics"] is not None:
        raw_economics = fields["lead_economics"]
        # Teto de custo ANTES de validar: o validador percorre todos os itens
        # (a tela precisa de todas as mensagens), e o corpo nao tem teto — um
        # cliente com 200 mil produtos ocuparia o worker. Aqui so a PRIMEIRA
        # mensagem sai, e nos dois cortes abaixo ela e provadamente a mesma que
        # o documento inteiro daria (os testes comparam com o validador cheio).
        if (
            isinstance(raw_economics, dict)
            and isinstance(raw_economics.get("products"), list)
            and isinstance(raw_economics.get("bands"), list)
        ):
            # Produtos demais: passada a checagem de forma (products E bands
            # listas — sem bands lista a primeira seria invalidShape), a ordem
            # do validador e noProducts (impossivel: len > 0) e logo tooManyProducts,
            # antes de qualquer item. Ela e o errors[0].
            if len(raw_economics["products"]) > LEAD_ECONOMICS_MAX_PRODUCTS:
                raise HTTPException(status_code=400, detail=LEAD_ECONOMICS_MESSAGES["tooManyProducts"])
            # Faixas NAO tem teto (2026-10-27): o cadastro aceita quantas o usuario
            # quiser, e o validador as percorre em tempo linear (set, nao lista).
        economics, economics_errors = validate_lead_economics(raw_economics)
        if economics_errors:
            # A primeira: a tela ja validou com as mesmas regras e mostra todas;
            # chegar aqui e cliente velho ou chamada direta.
            raise HTTPException(status_code=400, detail=economics_errors[0])
        fields["lead_economics"] = economics

    return fields


def _merge_target_cpr(current: Any, patch: Dict[str, Optional[float]]) -> Optional[Dict[str, float]]:
    """Mapa atual do pack + patch por evento (valor define, null remove). Vazio vira None."""
    merged: Dict[str, float] = {}
    if isinstance(current, dict):
        for key, value in current.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                merged[str(key)] = value
    for key, value in patch.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    return merged or None


# Datas e divisão segura vivem em entity_performance (migration 133): o agregador
# das telas de detalhe e as rotas usam a MESMA implementação.
_to_date = EP.to_date
_axis_5_days = EP.axis_5_days
_axis_date_range = EP.axis_date_range


def _resolve_mql_leadscore_min(user_id: str, pack_ids: Optional[List[str]] = None) -> Optional[float]:
    """Corte de leadscore para MQL dos packs selecionados, ou None se indefinido.

    O corte vive SO no pack (migration 110) — nao ha mais heranca de
    `user_preferences`. Retorna None quando nao ha packs, quando o pack nao tem
    corte, ou quando os packs selecionados discordam entre si.

    None significa NAO DEFINIDO, e nao zero. Zero afirmaria que todo lead e MQL,
    o que derruba o CPMQL e produz um numero excelente e falso — falha silenciosa
    na direcao que ninguem investiga. Quem consome precisa OMITIR MQL/CPMQL.

    Delega ao resolvedor SQL em vez de reimplementar a regra. As duas copias ja
    divergiram uma vez: esta aqui filtrava `user_id = ator` e, num pack
    COMPARTILHADO, nunca encontrava o pack. Com um resolvedor so, nao repete.
    """
    cleaned = [str(p).strip() for p in (pack_ids or []) if str(p or "").strip()]
    if not cleaned:
        return None

    try:
        # Service role: a RPC e helper interno, revogada de `authenticated`. O
        # escopo vem de `p_user_id`, que o resolvedor cruza com resolve_pack_access
        # — pack sem acesso simplesmente nao entra na conta.
        sb = get_supabase_service()
        res = sb.rpc(
            "resolve_pack_mql_leadscore_min",
            {"p_user_id": str(user_id), "p_pack_ids": cleaned},
        ).execute()
    except Exception as e:
        logger.warning("[MQL] Falha ao resolver corte de leadscore: %s", e)
        return None

    raw = res.data if res else None
    if raw is None:
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def _normalize_date_str(date_raw: Any) -> Optional[str]:
    if date_raw is None:
        return None
    if isinstance(date_raw, str):
        d = date_raw[:10] if len(date_raw) >= 10 else date_raw
    elif hasattr(date_raw, "strftime"):
        d = date_raw.strftime("%Y-%m-%d")
    else:
        d = str(date_raw)[:10]
    if len(d) != 10 or d[4] != "-" or d[7] != "-":
        return None
    return d


def _build_header_aggregates(items: List[Dict[str, Any]], action_type: Optional[str], averages: Dict[str, Any]) -> Dict[str, Any]:
    selected_key = str(action_type or "").strip()
    sum_spend = 0.0
    sum_results = 0.0

    for row in items:
        spend = float(row.get("spend") or 0)
        convs = row.get("conversions") or {}
        results = float(convs.get(selected_key) or 0) if selected_key and isinstance(convs, dict) else 0.0
        sum_spend += spend
        sum_results += results

    weighted = {
        "hook": float((averages or {}).get("hook") or 0),
        "scroll_stop": float((averages or {}).get("scroll_stop") or 0),
        "ctr": float((averages or {}).get("ctr") or 0),
        "website_ctr": float((averages or {}).get("website_ctr") or 0),
        "connect_rate": float((averages or {}).get("connect_rate") or 0),
        "cpm": float((averages or {}).get("cpm") or 0),
        "page_conv": 0.0,
    }

    per_action = (averages or {}).get("per_action_type") or {}
    if selected_key and isinstance(per_action, dict):
        selected_avg = per_action.get(selected_key) or {}
        if isinstance(selected_avg, dict):
            weighted["page_conv"] = float(selected_avg.get("page_conv") or 0)

    return {
        "sums": {
            "spend": sum_spend,
            "results": sum_results,
            "mqls": None,
        },
        "weighted_averages": weighted,
    }





def _extract_rpc_object_payload(raw_payload: Any, rpc_name: str) -> Dict[str, Any]:
    payload: Any = raw_payload
    if isinstance(payload, list):
        if len(payload) == 1 and isinstance(payload[0], dict):
            payload = payload[0]
        else:
            return {}
    if isinstance(payload, dict) and rpc_name in payload:
        payload = payload.get(rpc_name)
    return payload if isinstance(payload, dict) else {}


def _series_axis_for_request(date_start: str, date_stop: str, window: int) -> List[str]:
    full_axis = _axis_date_range(date_start, date_stop)
    w = max(1, int(window or 5))
    return full_axis[-w:] if len(full_axis) > w else full_axis


def _empty_series_for_axis(axis: List[str]) -> Dict[str, Any]:
    n = len(axis)
    return {
        "axis": axis,
        "hook": [None] * n,
        "scroll_stop": [None] * n,
        "hold_rate": [None] * n,
        "video_watched_p50": [None] * n,
        "video_watched_p75": [None] * n,
        "plays": [None] * n,
        "thruplays": [None] * n,
        "reach": [None] * n,
        "spend": [None] * n,
        "clicks": [None] * n,
        "inline_link_clicks": [None] * n,
        "ctr": [None] * n,
        "connect_rate": [None] * n,
        "lpv": [0] * n,
        "impressions": [None] * n,
        "cpm": [None] * n,
        "cpc": [None] * n,
        "cplc": [None] * n,
        "website_ctr": [None] * n,
        "conversions": [{} for _ in axis],
        "cpmql": [None] * n,
        "mqls": [None] * n,
    }


def _normalize_rankings_rpc_response(raw_payload: Any) -> Dict[str, Any]:
    """Normaliza payload da RPC para o contrato esperado do endpoint de rankings."""
    payload: Any = raw_payload

    # Os ramos de desempacotamento de `fetch_manager_analytics_aggregated` sairam na
    # migration 102, junto com a RPC — a chave nao pode mais aparecer no payload.
    if isinstance(payload, dict) and "fetch_manager_rankings_core_v2" in payload:
        payload = payload.get("fetch_manager_rankings_core_v2")
    elif isinstance(payload, list):
        if len(payload) == 1 and isinstance(payload[0], dict):
            payload = payload[0]
        else:
            payload = {"data": payload}

    if not isinstance(payload, dict):
        payload = {}

    data = payload.get("data")
    if not isinstance(data, list):
        data = []

    raw_conv = payload.get("available_conversion_types")
    available_conversion_types: List[str] = []
    if isinstance(raw_conv, list):
        available_conversion_types = [str(v) for v in raw_conv if v is not None]

    out: Dict[str, Any] = {
        "data": data,
        "available_conversion_types": available_conversion_types,
    }

    averages = payload.get("averages")
    if isinstance(averages, dict):
        out["averages"] = averages

    header_aggregates = payload.get("header_aggregates")
    if isinstance(header_aggregates, dict):
        out["header_aggregates"] = header_aggregates

    pagination = payload.get("pagination")
    if isinstance(pagination, dict):
        out["pagination"] = pagination

    # Sinal de conflito cross-silo (migration 105): linhas dedupadas porque o
    # mesmo (ad_id, date) existia em mais de um silo na selecao. E a camada 2 do
    # bloqueio de conflito — sem este passthrough a whitelist acima o engoliria
    # e o frontend nunca saberia que o total nao e exato.
    overlap = payload.get("overlap")
    if isinstance(overlap, dict):
        out["overlap"] = overlap

    # Dicionario id -> nome de campanhas e conjuntos (migration 136). Sem este
    # passthrough a whitelist acima o engoliria e a tela mostraria ids crus no
    # filtro de campanha — o dado chega do banco e morre aqui, em silencio.
    names = payload.get("names")
    if isinstance(names, dict):
        out["names"] = names

    return out


def _get_rankings_core_v2_rpc(req: RankingsRequest, user: Dict[str, Any], sb) -> Dict[str, Any]:
    f = req.filters or RankingsFilters()
    params: Dict[str, Any] = {
        "p_user_id": user["user_id"],
        "p_date_start": req.date_start,
        "p_date_stop": req.date_stop,
        "p_group_by": req.group_by,
        "p_pack_ids": req.pack_ids,
        "p_account_ids": f.adaccount_ids,
        "p_campaign_name_contains": f.campaign_name_contains,
        "p_adset_name_contains": f.adset_name_contains,
        "p_ad_name_contains": f.ad_name_contains,
        "p_campaign_id": f.campaign_id,
        "p_action_type": req.action_type,
        "p_include_leadscore": bool(req.include_leadscore),
        "p_include_custom": bool(req.include_custom),
        "p_include_available_conversion_types": bool(req.include_available_conversion_types),
        "p_limit": max(1, int(req.limit or 500)),
        "p_offset": max(0, int(req.offset or 0)),
        "p_order_by": (req.order_by or "spend"),
    }
    # Antes de disputar o slot: quem ja desistiu nao ocupa lugar na fila.
    abort_if_client_gone("rankings:antes_do_slot")
    # db_slot explicito MANTIDO de proposito (nao e redundancia com o slot do
    # cliente): so tendo o slot aqui fora da para checar desconexao DEPOIS de
    # ganhar a vez e ANTES de queimar 16 s de query. Dentro do cliente, adquirir
    # e executar sao atomicos e nao ha esse espaco. A reentrancia evita contar 2x.
    with db_slot("rankings_core_v2_rpc"):
        # Checar DEPOIS de conseguir o slot e ANTES de disparar a query: se o
        # cliente desistiu enquanto esperávamos na fila do semáforo, executar
        # aqui queimaria segundos de banco por nada. Leitura pura — seguro cortar.
        abort_if_client_gone("rankings:rpc_principal")
        rpc_result = sb.rpc("fetch_manager_rankings_core_v2", params).execute()
    return _normalize_rankings_rpc_response(rpc_result.data)


def _get_rankings_v161_raw(
    req: RankingsRequest,
    user: Dict[str, Any],
    sb,
    *,
    thumb_prefix: Optional[str],
) -> bytes:
    """A resposta da v161 como BYTES, sem decodificar.

    POR QUE BYTES
    -------------
    Decodificar a resposta em objetos Python e reescrevê-la custava, medido em 16/09
    com 10 mil linhas, 1–3 s só no `jsonable_encoder` do FastAPI, mais ~0,5 s de
    `json.loads`/`json.dumps` — para devolver um JSON que o banco já tinha montado.
    Com a 161 o banco entrega a resposta pronta (miniatura e `status_resolved`
    inclusos), e a rota só repassa.

    MESMA REQUISIÇÃO DA BIBLIOTECA
    ------------------------------
    `sb.rpc(...)` monta caminho, corpo e cabeçalhos; aqui só trocamos o `.execute()`
    (que decodifica) pela chamada direta na MESMA sessão. A sessão é a
    `_SlottedHTTPXClient`: o teto de concorrência de banco e o JWT do usuário vêm
    junto. Erro do PostgREST vira o mesmo `APIError` do `.execute()`, com `.code`
    (o `57014` continua sendo reconhecido pelo retry).
    """
    f = req.filters or RankingsFilters()
    params: Dict[str, Any] = {
        "p_user_id": user["user_id"],
        "p_date_start": req.date_start,
        "p_date_stop": req.date_stop,
        "p_group_by": req.group_by,
        "p_pack_ids": req.pack_ids,
        "p_account_ids": f.adaccount_ids,
        "p_campaign_name_contains": f.campaign_name_contains,
        "p_adset_name_contains": f.adset_name_contains,
        "p_ad_name_contains": f.ad_name_contains,
        "p_campaign_id": f.campaign_id,
        "p_action_type": req.action_type,
        "p_include_leadscore": bool(req.include_leadscore),
        "p_include_custom": bool(req.include_custom),
        "p_include_available_conversion_types": bool(req.include_available_conversion_types),
        "p_limit": max(1, int(req.limit or 500)),
        "p_offset": max(0, int(req.offset or 0)),
        "p_order_by": (req.order_by or "spend"),
        "p_thumb_public_prefix": thumb_prefix,
    }
    # 184: só para a função que conhece o parâmetro (a volta atrás para a v170 não quebra).
    if req.lead_period_starts and _config.ANALYTICS_MANAGER_COLUMNS_RPC in _config.LEAD_PERIOD_RPCS:
        params["p_lead_period_starts"] = req.lead_period_starts
    # 205: idem — sem a função que conhece a lista, a resposta é a tela inteira.
    if req.touched_ids is not None and _config.ANALYTICS_MANAGER_COLUMNS_RPC in _config.TOUCHED_IDS_RPCS:
        params["p_touched_ids"] = req.touched_ids
    abort_if_client_gone("rankings:antes_do_slot")
    # Slot explícito pelo mesmo motivo do `_get_rankings_core_v2_rpc`: checar
    # desconexão DEPOIS de ganhar a vez e ANTES de disparar a consulta.
    with db_slot("rankings_v161_rpc"):
        abort_if_client_gone("rankings:rpc_principal")
        rb = sb.rpc(_config.ANALYTICS_MANAGER_COLUMNS_RPC, params)
        headers = rb.headers.copy()
        # F5 ou troca de filtro no meio da carga: sem a etiqueta a consulta segue no
        # banco até o teto, disputando disco com a que a substitui (202).
        with cancel_db_on_disconnect() as tag:
            if tag:
                headers["x-hk-req"] = tag
            r = rb.session.request(rb.http_method, rb.path, json=rb.json, params=rb.params, headers=headers)
    if not r.is_success:
        abort_if_client_gone("rankings:rpc_cancelada")
        try:
            erro = r.json()
        except ValueError:
            erro = {"message": r.text[:500], "code": str(r.status_code), "hint": None, "details": None}
        raise APIError(erro if isinstance(erro, dict) else {"message": str(erro)[:500], "code": str(r.status_code)})
    return r.content


def _get_rankings_core_v2_rpc_with_retry(
    req: RankingsRequest,
    user: Dict[str, Any],
    sb,
    *,
    max_attempts: int,
    rpc_call=None,
) -> Any:
    """Executa RPC agregada com retry curto apenas para falhas transitÃ³rias.

    `rpc_call(req, user, sb)`: a chamada a repetir (padrão: a v155 via core_v2).
    """
    call = rpc_call or _get_rankings_core_v2_rpc
    attempts = max(1, int(max_attempts or 1))
    for attempt in range(1, attempts + 1):
        try:
            return call(req, user, sb)
        except ClientGone:
            # Cancelamento não é falha de RPC: não re-tentar, não virar 500.
            # Guarda obrigatória — ClientGone é Exception comum e este `except
            # Exception` a engoliria (ver client_disconnect.py).
            raise
        except Exception as e:
            is_transient = _is_transient_analytics_rpc_error(e)
            is_last = attempt >= attempts
            if is_last or not is_transient:
                raise

            delay_s = min(1.0, 0.25 * attempt)
            logger.warning(
                "[rankings_cutover] aggregated_rpc_retry attempt=%s/%s delay_s=%.2f group_by=%s range=%s..%s packs=%s error=%s",
                attempt + 1,
                attempts,
                delay_s,
                req.group_by,
                req.date_start,
                req.date_stop,
                len(req.pack_ids or []),
                e,
            )
            time.sleep(delay_s)


def _get_rankings_series_v2_rpc(req: RankingsSeriesRequest, user: Dict[str, Any], sb) -> Dict[str, Any]:
    keys = [str(k) for k in (req.group_keys or []) if str(k).strip()]
    if not keys:
        return {"series_by_group": {}, "window": req.window}

    f = req.filters or RankingsFilters()
    params: Dict[str, Any] = {
        "p_user_id": user["user_id"],
        "p_date_start": req.date_start,
        "p_date_stop": req.date_stop,
        "p_group_by": req.group_by,
        "p_pack_ids": req.pack_ids,
        "p_account_ids": f.adaccount_ids,
        "p_campaign_name_contains": f.campaign_name_contains,
        "p_adset_name_contains": f.adset_name_contains,
        "p_ad_name_contains": f.ad_name_contains,
        "p_action_type": req.action_type,
        "p_group_keys": keys,
        "p_window": req.window,
    }

    abort_if_client_gone("series:antes_do_slot")
    with db_slot("rankings_series_v2_rpc"):
        abort_if_client_gone("series:rpc")
        rpc_result = sb.rpc("fetch_manager_rankings_series_v2", params).execute()
    payload = _extract_rpc_object_payload(rpc_result.data, "fetch_manager_rankings_series_v2")
    raw_map = payload.get("series_by_group") if isinstance(payload.get("series_by_group"), dict) else {}

    axis = _series_axis_for_request(req.date_start, req.date_stop, req.window)
    series_by_group: Dict[str, Any] = {}
    for k in keys:
        entry = raw_map.get(k)
        if isinstance(entry, dict):
            series_by_group[k] = entry
        else:
            series_by_group[k] = _empty_series_for_axis(axis)

    return {
        "series_by_group": series_by_group,
        "window": int(payload.get("window") or req.window),
    }


def _get_rankings_series_v2_rpc_with_retry(
    req: RankingsSeriesRequest,
    user: Dict[str, Any],
    sb,
    *,
    max_attempts: int,
) -> Dict[str, Any]:
    """Executes series RPC with short retry only for transient failures."""
    attempts = max(1, int(max_attempts or 1))
    for attempt in range(1, attempts + 1):
        try:
            return _get_rankings_series_v2_rpc(req, user, sb)
        except ClientGone:
            raise
        except Exception as e:
            is_transient = _is_transient_analytics_rpc_error(e)
            is_last = attempt >= attempts
            if is_last or not is_transient:
                raise

            delay_s = min(1.0, 0.25 * attempt)
            logger.warning(
                "[rankings_series] rpc_retry attempt=%s/%s delay_s=%.2f group_by=%s range=%s..%s packs=%s group_keys=%s error=%s",
                attempt + 1,
                attempts,
                delay_s,
                req.group_by,
                req.date_start,
                req.date_stop,
                len(req.pack_ids or []),
                len(req.group_keys or []),
                e,
            )
            time.sleep(delay_s)


def _get_rankings_retention_v2_rpc(req: RankingsRetentionRequest, user: Dict[str, Any], sb) -> Dict[str, Any]:
    f = req.filters or RankingsFilters()
    params: Dict[str, Any] = {
        "p_user_id": user["user_id"],
        "p_date_start": req.date_start,
        "p_date_stop": req.date_stop,
        "p_group_by": req.group_by,
        "p_pack_ids": req.pack_ids,
        "p_account_ids": f.adaccount_ids,
        "p_campaign_name_contains": f.campaign_name_contains,
        "p_adset_name_contains": f.adset_name_contains,
        "p_ad_name_contains": f.ad_name_contains,
        "p_group_key": req.group_key,
    }
    abort_if_client_gone("retention:antes_do_slot")
    with db_slot("rankings_retention_v2_rpc"):
        abort_if_client_gone("retention:rpc")
        rpc_result = sb.rpc(_config.ANALYTICS_RETENTION_RPC, params).execute()
    payload = _extract_rpc_object_payload(rpc_result.data, _config.ANALYTICS_RETENTION_RPC)

    group_key = str(payload.get("group_key") or req.group_key or "")
    curve = payload.get("video_play_curve_actions")
    if not isinstance(curve, list):
        curve = []

    return {
        "group_key": group_key,
        "video_play_curve_actions": curve,
    }

def _get_storage_thumb_if_any(ad_row: Dict[str, Any]) -> Optional[str]:
    """Retorna URL pÃºblica do Storage se `thumb_storage_path` existir; senÃ£o None."""
    try:
        p = str(ad_row.get("thumb_storage_path") or "").strip()
        if not p:
            return None
        return build_public_storage_url(DEFAULT_BUCKET, p)
    except Exception:
        return None


def _is_storage_thumbnail_url(value: Any) -> bool:
    try:
        v = str(value or "").strip()
        return "/storage/v1/object/public/" in v
    except Exception:
        return False


def _hydrate_storage_thumbnails_for_rankings_rows(
    sb,
    user_id: str,
    rows: List[Dict[str, Any]],
) -> Dict[str, int]:
    """Ensure rankings rows use Storage thumbnail URLs when available in ads.thumb_storage_path.

    Sem consulta quando a linha ja traz `thumb_storage_path` (a RPC devolve desde a v116;
    medido em 2026-08-27: 396 de 397 linhas ja vinham com o caminho e a rota consultava
    `ads` mesmo assim). So vai ao banco para linhas SEM a chave — payload de RPC antiga.
    """
    if not rows:
        return {"rows": 0, "candidates": 0, "storage_found": 0, "overridden": 0}

    candidate_ad_ids: Set[str] = set()
    ad_id_to_storage: Dict[str, str] = {}
    for row in rows:
        ad_id = str(row.get("ad_id") or "").strip()
        if not ad_id:
            continue
        current_thumb = row.get("thumbnail")
        if _is_storage_thumbnail_url(current_thumb):
            continue
        if "thumb_storage_path" in row:
            # a linha e a fonte: caminho presente -> URL; ausente -> nao ha miniatura no Storage
            storage_url = _get_storage_thumb_if_any(row)
            if storage_url:
                ad_id_to_storage[ad_id] = storage_url
            continue
        candidate_ad_ids.add(ad_id)

    if not candidate_ad_ids and not ad_id_to_storage:
        return {"rows": len(rows), "candidates": 0, "storage_found": 0, "overridden": 0}

    batch_size = 500
    candidate_list = sorted(candidate_ad_ids)
    for i in range(0, len(candidate_list), batch_size):
        batch = candidate_list[i : i + batch_size]
        try:
            # Sem db_slot explicito: o cliente do Supabase ja pega o slot em toda
            # chamada ao PostgREST (ver _SlottedHTTPXClient). Aqui nao ha checkpoint
            # pos-aquisicao para justificar o slot externo — seria so redundancia.
            res = (
                sb.table("ads")
                .select("ad_id,thumb_storage_path")
                .in_("user_id", _silos(user_id))
                .in_("ad_id", batch)
                .execute()
            )
            for ad_row in (res.data or []):
                ad_id = str(ad_row.get("ad_id") or "").strip()
                storage_url = _get_storage_thumb_if_any(ad_row)
                if ad_id and storage_url:
                    ad_id_to_storage[ad_id] = storage_url
        except Exception as e:
            logger.warning("[rankings_cutover] failed to hydrate storage thumbnails batch=%s err=%s", len(batch), e)

    overridden = 0
    for row in rows:
        ad_id = str(row.get("ad_id") or "").strip()
        if not ad_id:
            continue
        storage_url = ad_id_to_storage.get(ad_id)
        if not storage_url:
            continue
        if row.get("thumbnail") != storage_url:
            row["thumbnail"] = storage_url
            overridden += 1

    return {
        "rows": len(rows),
        "candidates": len(candidate_ad_ids),
        "storage_found": len(ad_id_to_storage),
        "overridden": overridden,
    }


def _hydrate_media_type_for_rankings_rows(
    sb,
    user_id: str,
    rows: List[Dict[str, Any]],
) -> int:
    """Set media_type on each row by looking up ad_name in the ads table.

    So para linhas SEM a chave `media_type`: a RPC v132 (migration 132) ja a calcula por
    indice. Antes, esta funcao baixava TODAS as copias de cada criativo — medido em
    2026-08-27: 15 requisicoes e 13.764 linhas de `ads` para carimbar 397 linhas,
    8,5 s frio / 2,2 s quente. Com a RPC nova: zero requisicoes.
    """
    if not rows:
        return 0

    pending = [r for r in rows if "media_type" not in r]
    if not pending:
        return 0
    ad_names: List[str] = list({str(r.get("ad_name") or "").strip() for r in pending if r.get("ad_name")})
    if not ad_names:
        return 0

    # Precedência por nome: video > image; 'unknown' nunca entra no mapa — um nome
    # com instâncias em estados mistos (ex.: cópia recém-criada ainda 'unknown' ao
    # lado de instâncias 'video') deve reportar o tipo definitivo, não o acidental
    # de qual linha o banco devolveu primeiro.
    precedence = {"video": 2, "image": 1}
    name_to_media_type: Dict[str, str] = {}
    batch_size = 200
    for i in range(0, len(ad_names), batch_size):
        batch = ad_names[i : i + batch_size]
        try:
            # ad_name é duplicado em massa (dezenas de instâncias por nome): 200 nomes
            # passam fácil das 1000 linhas que o PostgREST corta em silêncio → paginar.
            # SEM db_slot aqui de proposito. `_fetch_all_paginated` ja pega um slot
            # POR PAGINA (via with_postgrest_retry). Um slot externo, por causa da
            # reentrancia, tornaria os internos no-op e seguraria UM slot escasso
            # durante toda a paginacao e todos os sleeps de backoff — que e
            # exatamente o que db_concurrency.py proibe. Com fan-out de ~27x em
            # ad_name, 200 nomes viram varias paginas de 1000 linhas.
            ads_rows = supabase_repo._fetch_all_paginated(
                sb,
                "ads",
                "ad_name, media_type",
                lambda q, b=batch: q.in_("user_id", _silos(user_id)).in_("ad_name", b).order("ad_id"),
            )
            for ad_row in ads_rows:
                name = str(ad_row.get("ad_name") or "").strip()
                mt = str(ad_row.get("media_type") or "").strip()
                rank = precedence.get(mt)
                if not name or rank is None:
                    continue
                if rank > precedence.get(name_to_media_type.get(name, ""), 0):
                    name_to_media_type[name] = mt
        except Exception as e:
            logger.warning("[rankings_media_type] hydration failed batch=%s err=%s", len(batch), e)

    hydrated = 0
    for row in pending:
        name = str(row.get("ad_name") or "").strip()
        mt = name_to_media_type.get(name)
        if mt:
            row["media_type"] = mt
            hydrated += 1

    return hydrated


def _silos(user_id) -> List[str]:
    """Normaliza o parametro de silo dos hidratadores para lista.

    As linhas de rankings vem da RPC multi-dono e podem misturar silos (pack
    compartilhado). Hidratar miniatura/transcricao/media_type filtrando so pelo
    silo do ATOR devolvia vazio para tudo que pertence ao DONO — e o sintoma
    (sem thumb, sem icone de transcricao) parece "dado faltando", nao bug.
    """
    if isinstance(user_id, (list, tuple, set)):
        return [str(u) for u in user_id if u]
    return [str(user_id)] if user_id else []


def _pack_name_snapshot(pack_id: str) -> Optional[str]:
    """Nome do pack ANTES da acao, para o log de autoria (P3.5).

    Vale a leitura extra porque as duas acoes que a usam — renomear e apagar —
    sao raras e destroem justamente a informacao que se quer registrar: depois
    do write nao existe mais de onde tirar "de que nome para qual" nem "qual
    pack era esse que sumiu".
    """
    try:
        res = (
            get_supabase_service()
            .table("packs").select("name").eq("id", str(pack_id)).limit(1).execute()
        )
        rows = res.data or []
        return (rows[0].get("name") if rows else None)
    except Exception:
        return None  # nome e enfeite; nunca derrubar a acao por causa dele



def _hydrate_transcription_flags_for_rankings_rows(
    sb,
    user_id: str,
    rows: List[Dict[str, Any]],
) -> int:
    """Set has_transcription=True on rows whose ad_name has a completed transcription.

    So para linhas SEM a chave `has_transcription` (a RPC v132 ja a devolve).
    """
    if not rows:
        return 0

    pending = [r for r in rows if "has_transcription" not in r]
    if not pending:
        return 0
    ad_names: List[str] = []
    for row in pending:
        name = str(row.get("ad_name") or "").strip()
        if name:
            ad_names.append(name)

    if not ad_names:
        return 0

    unique_names = list(set(ad_names))
    completed_names: Set[str] = set()
    batch_size = 200
    for i in range(0, len(unique_names), batch_size):
        batch = unique_names[i : i + batch_size]
        try:
            # Idem: o slot vem do cliente. Ver _SlottedHTTPXClient.
            res = (
                sb.table("ad_transcriptions")
                .select("ad_name")
                .in_("user_id", _silos(user_id))
                .eq("status", "completed")
                .in_("ad_name", batch)
                .execute()
            )
            for tr_row in (res.data or []):
                name = str(tr_row.get("ad_name") or "").strip()
                if name:
                    completed_names.add(name)
        except Exception as e:
            logger.warning("[rankings_transcription_hydration] batch failed batch=%s err=%s", len(batch), e)

    flagged = 0
    for row in pending:
        name = str(row.get("ad_name") or "").strip()
        if name in completed_names:
            row["has_transcription"] = True
            flagged += 1

    return flagged


def _get_rankings_v161_response(
    req: RankingsRequest,
    user: Dict[str, Any],
    sb,
    *,
    started_at: float,
    is_probe: bool,
) -> Response:
    """Caminho da 161: a v161 responde pronta; a rota repassa.

    `format="columns"`: os bytes do banco, sem tocar. `format="rows"` (aba aberta com
    o JavaScript anterior ao deploy): as colunas viram linhas aqui e a resposta tem o
    formato antigo — sem a hidratação Python, que a 161 já fez no banco, e sem o
    `jsonable_encoder` (JSONResponse serializa direto).
    """
    thumb_prefix = public_storage_prefix(DEFAULT_BUCKET)
    try:
        raw = _get_rankings_core_v2_rpc_with_retry(
            req,
            user,
            sb,
            max_attempts=2 if req.group_by == "ad_id" else 1,
            rpc_call=lambda r, u, s: _get_rankings_v161_raw(r, u, s, thumb_prefix=thumb_prefix),
        )
    except ClientGone:
        raise
    except Exception as e:
        elapsed_ms = (time.perf_counter() - started_at) * 1000.0
        logger.exception(
            "[rankings] rpc_failed v161 elapsed_ms=%.2f group_by=%s range=%s..%s packs=%s limit=%s format=%s is_probe=%s error=%s",
            elapsed_ms, req.group_by, req.date_start, req.date_stop, len(req.pack_ids or []),
            int(req.limit or 0), req.format, is_probe, e,
        )
        raise HTTPException(status_code=500, detail="Erro ao consultar analytics agregados.")

    rpc_ms = (time.perf_counter() - started_at) * 1000.0
    # O navegador pode ter desistido durante a consulta: não montar resposta para ninguém.
    abort_if_client_gone("rankings:resposta")

    if req.format == "columns":
        logger.info(
            "[rankings] rpc_success %s format=columns elapsed_ms=%.2f group_by=%s range=%s..%s packs=%s bytes=%s is_probe=%s",
            _config.ANALYTICS_MANAGER_COLUMNS_RPC, rpc_ms, req.group_by, req.date_start, req.date_stop, len(req.pack_ids or []), len(raw), is_probe,
        )
        return Response(content=raw, media_type="application/json")

    primary = _normalize_rankings_rpc_response(as_row_payload(json.loads(raw)))
    logger.info(
        "[rankings] rpc_success %s format=rows elapsed_ms=%.2f total_ms=%.2f group_by=%s range=%s..%s packs=%s rows=%s bytes=%s is_probe=%s",
        _config.ANALYTICS_MANAGER_COLUMNS_RPC, rpc_ms, (time.perf_counter() - started_at) * 1000.0, req.group_by, req.date_start, req.date_stop,
        len(req.pack_ids or []), len(primary.get("data") or []), len(raw), is_probe,
    )
    return JSONResponse(content=primary)


@router.post("/rankings")
@router.post("/ad-performance")
def get_rankings(req: RankingsRequest, user=Depends(get_current_user)):
    sb = _get_analytics_supabase(user["token"])

    if not req.pack_ids or len(req.pack_ids) == 0:
        return {
            "data": [],
            "available_conversion_types": [],
        }

    started_at = time.perf_counter()
    req_limit = int(req.limit or 0)
    req_include_act = bool(req.include_available_conversion_types)
    req_include_lead = bool(req.include_leadscore)
    req_include_series = bool(req.include_series)
    is_probe = (
        req_limit == 1
        and req_include_act
        and not req_include_lead
        and not req_include_series
    )
    logger.info(
        "[rankings] request_start group_by=%s range=%s..%s packs=%s include_series=%s include_leadscore=%s include_act=%s limit=%s offset=%s action_type=%s is_probe=%s",
        req.group_by,
        req.date_start,
        req.date_stop,
        len(req.pack_ids or []),
        req_include_series,
        req_include_lead,
        req_include_act,
        req_limit,
        int(req.offset or 0),
        req.action_type or "",
        is_probe,
    )
    if _config.ANALYTICS_MANAGER_V161:
        return _get_rankings_v161_response(req, user, sb, started_at=started_at, is_probe=is_probe)
    try:
        max_rpc_attempts = 2 if req.group_by == "ad_id" else 1
        primary = _get_rankings_core_v2_rpc_with_retry(
            req,
            user,
            sb,
            max_attempts=max_rpc_attempts,
        )
    except ClientGone:
        # Cliente desligou: nao e erro de consulta. Sem esta guarda o
        # `except Exception` abaixo transformaria o cancelamento num 500.
        raise
    except Exception as e:
        elapsed_ms = (time.perf_counter() - started_at) * 1000.0
        logger.exception(
            "[rankings] rpc_failed elapsed_ms=%.2f group_by=%s range=%s..%s packs=%s limit=%s is_probe=%s error=%s",
            elapsed_ms,
            req.group_by,
            req.date_start,
            req.date_stop,
            len(req.pack_ids or []),
            req_limit,
            is_probe,
            e,
        )
        raise HTTPException(status_code=500, detail="Erro ao consultar analytics agregados.")

    elapsed_ms = (time.perf_counter() - started_at) * 1000.0

    # CHECKPOINT — daqui para baixo é só ENRIQUECIMENTO somente-leitura (silos,
    # miniatura, transcrição, tipo de mídia). Se o navegador já desligou (troca
    # de filtro no Manager, aba fechada), tudo isso é trabalho para o lixo
    # segurando conexão de banco. É seguro cortar aqui: nada abaixo escreve.
    abort_if_client_gone("rankings:hidratacao")

    # Silos das linhas: dono de cada pack selecionado + o proprio ator.
    _owner_map = {}
    try:
        if req.pack_ids:
            _owner_map = supabase_repo.resolve_pack_owner_map(str(user["user_id"]), list(req.pack_ids))
    except Exception as _e:
        logger.warning("[RANKINGS] Falha ao resolver donos p/ hidratacao (best-effort): %s", _e)
    _hydrate_silos = sorted({str(user["user_id"]), *(str(v) for v in _owner_map.values())})
    # Cliente: ampliar o filtro de user_id NAO basta — o cliente do ator carrega RLS,
    # que descarta as linhas do dono antes de qualquer filtro nosso. Com silo alheio
    # no conjunto, a leitura desce para service role. O escopo continua derivado aqui
    # dentro (resolve_pack_owner_map), nunca de parametro do cliente.
    _hydrate_sb = sb if len(_hydrate_silos) <= 1 else get_supabase_service()

    hydration_stats = _hydrate_storage_thumbnails_for_rankings_rows(
        sb=_hydrate_sb,
        user_id=_hydrate_silos,
        rows=primary.get("data") or [],
    )
    # Cada hidratação é uma varredura em lotes sobre o banco. Reconferir entre
    # elas corta a cauda quando o cliente desiste no meio (as três somadas
    # chegaram a dominar o tempo da request nos logs de 2026-08-24).
    abort_if_client_gone("rankings:transcricao")
    transcription_flagged = _hydrate_transcription_flags_for_rankings_rows(
        sb=_hydrate_sb,
        user_id=_hydrate_silos,
        rows=primary.get("data") or [],
    )
    abort_if_client_gone("rankings:media_type")
    media_type_hydrated = _hydrate_media_type_for_rankings_rows(
        sb=_hydrate_sb,
        user_id=_hydrate_silos,
        rows=primary.get("data") or [],
    )
    # status_resolved: permite à UI distinguir "status desconhecido" (mostra "—") de um status
    # real. Sem isso, ad com effective_status NULL renderiza o toggle como se estivesse ativo.
    for row in (primary.get("data") or []):
        if isinstance(row, dict):
            status = row.get("effective_status")
            row["status_resolved"] = bool(str(status).strip()) if status is not None else False

    act_count = len(primary.get("available_conversion_types") or []) if isinstance(primary.get("available_conversion_types"), list) else 0
    logger.info(
        "[rankings] rpc_success elapsed_ms=%.2f group_by=%s range=%s..%s packs=%s rows=%s act_count=%s is_probe=%s hydrated=%s transcription_flagged=%s media_type_hydrated=%s",
        elapsed_ms,
        req.group_by,
        req.date_start,
        req.date_stop,
        len(req.pack_ids or []),
        len(primary.get("data") or []),
        act_count,
        is_probe,
        hydration_stats,
        transcription_flagged,
        media_type_hydrated,
    )

    return primary


@router.post("/rankings/series")
@router.post("/ad-performance/series")
def get_rankings_series(req: RankingsSeriesRequest, user=Depends(get_current_user)):
    started_at = time.perf_counter()
    context = {
        "group_by": req.group_by,
        "date_start": req.date_start,
        "date_stop": req.date_stop,
        "pack_count": len(req.pack_ids or []),
        "group_keys_count": len(req.group_keys or []),
        "window": req.window,
    }
    sb = _get_analytics_supabase(user["token"])
    logger.info("[rankings_series] request_start context=%s", context)
    if not req.pack_ids or len(req.pack_ids) == 0:
        logger.info(
            "[rankings_series] skip_empty_packs elapsed_ms=%.2f context=%s",
            (time.perf_counter() - started_at) * 1000.0,
            context,
        )
        return {"series_by_group": {}, "window": req.window}

    try:
        max_rpc_attempts = 2 if req.group_by == "ad_id" else 1
        payload = _get_rankings_series_v2_rpc_with_retry(
            req,
            user,
            sb,
            max_attempts=max_rpc_attempts,
        )
        series_by_group = payload.get("series_by_group") if isinstance(payload, dict) else {}

        def _series_has_signal(series: Any) -> bool:
            if not isinstance(series, dict):
                return False

            for metric in ("spend", "clicks", "inline_link_clicks", "hook", "ctr", "connect_rate", "lpv", "impressions", "cpm", "cpc", "cplc", "website_ctr", "cpmql", "mqls"):
                values = series.get(metric)
                if isinstance(values, list) and any(isinstance(v, (int, float)) and float(v) != 0.0 for v in values):
                    return True

            conv_values = series.get("conversions")
            if isinstance(conv_values, list):
                for item in conv_values:
                    if isinstance(item, dict) and any(float(v or 0) != 0.0 for v in item.values()):
                        return True

            return False

        non_empty_groups = sum(1 for s in (series_by_group or {}).values() if _series_has_signal(s))
        logger.info(
            "[rankings_series] success elapsed_ms=%.2f context=%s returned_groups=%s non_empty_groups=%s",
            (time.perf_counter() - started_at) * 1000.0,
            context,
            len(series_by_group or {}),
            non_empty_groups,
        )
        return payload
    except ClientGone:
        # Cliente desligou: nao e erro de consulta. Sem esta guarda o
        # `except Exception` abaixo transformaria o cancelamento num 500.
        raise
    except Exception as e:
        logger.exception(
            "[rankings_series] failed elapsed_ms=%.2f context=%s error=%s",
            (time.perf_counter() - started_at) * 1000.0,
            context,
            e,
        )
        raise HTTPException(status_code=500, detail="Erro ao consultar series do Manager.")


@router.post("/rankings/retention")
@router.post("/ad-performance/retention")
def get_rankings_retention(req: RankingsRetentionRequest, user=Depends(get_current_user)):
    started_at = time.perf_counter()
    context = {
        "group_by": req.group_by,
        "group_key": req.group_key,
        "date_start": req.date_start,
        "date_stop": req.date_stop,
        "pack_count": len(req.pack_ids or []),
    }
    sb = _get_analytics_supabase(user["token"])
    if not req.pack_ids or len(req.pack_ids) == 0:
        logger.info(
            "[rankings_retention] skip_empty_packs elapsed_ms=%.2f context=%s",
            (time.perf_counter() - started_at) * 1000.0,
            context,
        )
        return {"group_key": req.group_key, "video_play_curve_actions": []}

    try:
        payload = _get_rankings_retention_v2_rpc(req, user, sb)
        curve = payload.get("video_play_curve_actions") if isinstance(payload, dict) else []
        logger.info(
            "[rankings_retention] success elapsed_ms=%.2f context=%s curve_points=%s",
            (time.perf_counter() - started_at) * 1000.0,
            context,
            len(curve or []),
        )
        return payload
    except ClientGone:
        # Cliente desligou: nao e erro de consulta. Sem esta guarda o
        # `except Exception` abaixo transformaria o cancelamento num 500.
        raise
    except Exception as e:
        logger.exception(
            "[rankings_retention] failed elapsed_ms=%.2f context=%s error=%s",
            (time.perf_counter() - started_at) * 1000.0,
            context,
            e,
        )
        raise HTTPException(status_code=500, detail="Erro ao consultar retencao do Manager.")



def _entity_payload(user: Dict[str, Any], **kw) -> Dict[str, Any]:
    """Uma chamada a fetch_entity_performance_v133 com o JWT do ator.

    42501 (pack inacessível na seleção / ator ≠ p_user_id) → 403, como o Manager;
    22023 (parâmetro inválido) → 400. O resto sobe como antes (500 genérico).
    """
    sb = get_supabase_for_user(user["token"])
    try:
        return EP.fetch_entity_performance(sb, user_id=user["user_id"], **kw)
    except EP.EntityPerformanceForbidden:
        raise HTTPException(status_code=403, detail="Pack inacessivel na selecao.")
    except EP.EntityPerformanceBadRequest as e:
        raise HTTPException(status_code=400, detail=str(e))


def _entity_thumbnail(group: Dict[str, Any]) -> Optional[str]:
    return _get_storage_thumb_if_any({"thumb_storage_path": group.get("thumb_storage_path")})


def _lead_period_field(t: Dict[str, Any], include_leadscore: bool) -> Dict[str, Any]:
    """`leadscore_by_period` (184) só quando a consulta mandou cortes: sem eles, o
    contrato da rota fica exatamente o de antes (nem a chave aparece)."""
    if not include_leadscore or t.get("leads_by_period") is None:
        return {}
    return {"leadscore_by_period": t["leads_by_period"]}


def _entity_child_item(
    group: Dict[str, Any],
    axis: List[str],
    mql: Optional[float],
    include_leadscore: bool,
    *,
    incluir_serie: bool = True,
) -> Dict[str, Any]:
    """Linha-filha (um anúncio) no contrato de /children — comum a ad-name e adset-id.

    `incluir_serie=False`: `series` sai como `null` para TODA linha. As telas de
    filhos não desenham a mini-série — quem a usa é o modal de um anúncio, que a
    busca por `/rankings/ad-id/{id}` (mesmo `EP.series_of`, mesmos 5 dias). Medido
    em 15/09 com 630 anúncios: a série era 35% do que saía do banco e ~1/3 do tempo.
    Devolver `null` explícito, e não um objeto de nulls, deixa o contrato legível:
    "esta rota não tem série", em vez de "esta rota tem série sem dados".

    HISTÓRICO, para quem um dia religar a série aqui: havia um
    `series_null_when_empty` porque as duas rotas divergiam — o filho por ad_name
    devolvia `null` para o anúncio sem nenhum dia no eixo de 5 dias, e o de adset
    devolvia o objeto com nulls. Com as duas em `null` sempre, esse flag passou a
    não ter efeito observável e saiu (160). Religar a série exige decidir de novo
    o que fazer com o anúncio sem dia no eixo.
    """
    t = EP.totals_of(group)
    d = EP.derived_of(t)
    status = group.get("effective_status")
    return {
        "account_id": group.get("account_id"),
        # Packs de onde vieram as metricas desta filha, restritos a selecao
        # (migration 134). E o que permite filtrar a visao expandida por Pack —
        # sem isto o campo nao existiria na linha e o filtro zeraria a tabela.
        "pack_ids": group.get("pack_ids") or [],
        "ad_id": group.get("ad_id"),
        "ad_name": group.get("ad_name"),
        "effective_status": status,
        "status_resolved": bool(str(status).strip()) if status is not None else False,
        "campaign_name": group.get("campaign_name"),
        "adset_name": group.get("adset_name"),
        "impressions": t["impressions"],
        "clicks": t["clicks"],
        "inline_link_clicks": t["inline_link_clicks"],
        "spend": t["spend"],
        "lpv": t["lpv"],
        "plays": t["plays"],
        "video_total_thruplays": t["thruplays"],
        "hook": d["hook"],
        "hold_rate": d["hold_rate"],
        "video_watched_p50": d["video_watched_p50"],
        "video_watched_p75": d["video_watched_p75"],
        "scroll_stop": d["scroll_stop"],
        "ctr": d["ctr"],
        "connect_rate": d["connect_rate"],
        "cpm": d["cpm"],
        "website_ctr": d["website_ctr"],
        "reach": t["reach"],
        "frequency": d["frequency"],
        "conversions": t["conversions"],
        "leadscore_values": t["leadscore_values"] if include_leadscore else [],
        **_lead_period_field(t, include_leadscore),
        # 140: histogramas das colunas vinculadas ({} quando a rota não pediu)
        "custom_histograms": t["custom_histograms"],
        "thumbnail": _entity_thumbnail(group),
        "series": None if not incluir_serie else EP.series_of(group, axis, mql),
    }


_CHILDREN_ORDER_KEYS = {"hook", "hold_rate", "cpr", "spend", "ctr", "connect_rate", "page_conv"}


def _sort_children(items: List[Dict[str, Any]], order_by: Optional[str]) -> None:
    order = (order_by or "").lower()
    if order in _CHILDREN_ORDER_KEYS:
        items.sort(key=lambda x: (x.get(order) or 0), reverse=(order != "cpr"))


# `:path` porque nome de anúncio pode ter "/": o servidor decodifica %2F antes de
# escolher a rota, e `{ad_name}` não casa com barra (404 e "Erro ao carregar variações.").
# O sufixo fixo (/details, /children, /history) desfaz a ambiguidade.
@router.get("/rankings/ad-name/{ad_name:path}/details")
def get_ad_name_details(
    ad_name: str,
    date_start: str,
    date_stop: str,
    include_leadscore: bool = True,
    pack_ids: Optional[List[str]] = Query(default=None),
    user=Depends(get_current_user),
    # 140: por ÚLTIMO de propósito — os testes chamam as rotas por posição.
    include_custom: bool = False,
    # 184: cortes das vigências da economia do lead (também por último). `Annotated` e
    # não `= Query(...)`: chamada direta (os testes) recebe None, não o objeto do Query.
    lead_period_starts: Annotated[Optional[List[str]], Query()] = None,
):
    """Detalhe agregado de todos os ad_ids com o mesmo ad_name no período (read model,
    migration 133). Com `pack_ids`, só as métricas dos packs selecionados.
    `include_custom` (140): traz custom_histograms das colunas vinculadas da planilha."""
    axis = _axis_5_days(date_stop)
    payload = _entity_payload(
        user, date_start=date_start, date_stop=date_stop, entity="ad_name", entity_id=ad_name,
        pack_ids=pack_ids, group_by="entity", include_curve=True, series_days=5,
        include_custom=include_custom,
        lead_period_starts=_lead_period_starts_query(lead_period_starts),
    )
    g = EP.single_group(payload)
    if g is None:
        raise HTTPException(status_code=404, detail=f"Ad name '{ad_name}' não encontrado no período especificado")
    mql = payload["mql_leadscore_min"]
    t = EP.totals_of(g)
    d = EP.derived_of(t)
    return {
        "account_id": g.get("account_id"),
        "ad_name": ad_name,
        "campaign_name": g.get("campaign_name"),
        "adset_name": g.get("adset_name"),
        "impressions": t["impressions"],
        "clicks": t["clicks"],
        "inline_link_clicks": t["inline_link_clicks"],
        "spend": t["spend"],
        "lpv": t["lpv"],
        "plays": t["plays"],
        "video_total_thruplays": t["thruplays"],
        "hook": d["hook"],
        "hold_rate": d["hold_rate"],
        "video_watched_p50": d["video_watched_p50"],
        "video_watched_p75": d["video_watched_p75"],
        "ctr": d["ctr"],
        "connect_rate": d["connect_rate"],
        "cpm": d["cpm"],
        "website_ctr": d["website_ctr"],
        "reach": t["reach"],
        "frequency": d["frequency"],
        "conversions": t["conversions"],
        "leadscore_values": t["leadscore_values"] if include_leadscore else [],
        **_lead_period_field(t, include_leadscore),
        "custom_histograms": t["custom_histograms"],
        "thumbnail": _entity_thumbnail(g),
        "video_play_curve_actions": EP.curve_of(g),
        "ad_count": int(g.get("ad_count") or 0),
        "series": EP.series_of(g, axis, mql),
    }


@router.get("/rankings/ad-name/{ad_name:path}/children")
def get_rankings_children(
    ad_name: str,
    date_start: str,
    date_stop: str,
    order_by: Optional[str] = None,
    include_leadscore: bool = True,
    pack_ids: Optional[List[str]] = Query(default=None),
    user=Depends(get_current_user),
    include_custom: bool = False,
    # 184: cortes das vigências da economia do lead (também por último). `Annotated` e
    # não `= Query(...)`: chamada direta (os testes) recebe None, não o objeto do Query.
    lead_period_starts: Annotated[Optional[List[str]], Query()] = None,
):
    """Linhas-filhas (um anúncio por ad_id) de um ad_name no período (read model,
    migration 133). Com `pack_ids`, só os packs selecionados.

    SEM mini-série por anúncio (160): a tabela de variações não a desenha, e montá-la
    custava 35% do que saía do banco. Quem precisa da série é o modal de um anúncio,
    que a busca por `/rankings/ad-id/{id}`."""
    axis = _axis_5_days(date_stop)
    payload = _entity_payload(
        user, date_start=date_start, date_stop=date_stop, entity="ad_name", entity_id=ad_name,
        pack_ids=pack_ids, group_by="ad_id", include_curve=False, series_days=0,
        include_custom=include_custom,
        lead_period_starts=_lead_period_starts_query(lead_period_starts),
    )
    mql = payload["mql_leadscore_min"]
    items: List[Dict[str, Any]] = []
    for g in payload["groups"]:
        item = _entity_child_item(g, axis, mql, include_leadscore, incluir_serie=False)
        item["ad_name"] = ad_name
        items.append(item)
    _sort_children(items, order_by)
    return {"data": items}


@router.get("/rankings/campaign-id/{campaign_id}/children")
def get_campaign_children(
    campaign_id: str,
    date_start: str,
    date_stop: str,
    order_by: Optional[str] = None,
    action_type: Optional[str] = None,
    include_leadscore: bool = True,
    pack_ids: Optional[List[str]] = Query(default=None),
    user=Depends(get_current_user),
    include_custom: bool = False,
    # 184: cortes das vigências da economia do lead (também por último). `Annotated` e
    # não `= Query(...)`: chamada direta (os testes) recebe None, não o objeto do Query.
    lead_period_starts: Annotated[Optional[List[str]], Query()] = None,
):
    """Retorna linhas-filhas agregadas por adset_id para um campaign_id no período.

    SEM série: `include_series=False` abaixo. A docstring dizia o contrário e estava
    errada desde antes da 160 — as três rotas que alimentam a tabela de filhos (esta,
    a de ad_name e a de adset_id) devolvem `series` vazia ou nula.
    """
    req = RankingsRequest(
        date_start=date_start,
        date_stop=date_stop,
        group_by="adset_id",
        action_type=action_type,
        order_by=order_by,
        limit=10000,
        offset=0,
        filters=RankingsFilters(campaign_id=campaign_id),
        pack_ids=pack_ids,
        include_series=False,
        include_leadscore=include_leadscore,
        include_custom=include_custom,
        include_available_conversion_types=False,
        lead_period_starts=_lead_period_starts_query(lead_period_starts),
    )
    sb = _get_analytics_supabase(user["token"])
    if _config.ANALYTICS_MANAGER_V161:
        # Sem prefixo de miniatura de propósito: esta rota nunca hidratou a miniatura
        # do Storage, e as linhas de conjunto seguem como eram (a tela não a mostra).
        result = _normalize_rankings_rpc_response(
            as_row_payload(json.loads(_get_rankings_v161_raw(req, user, sb, thumb_prefix=None)))
        )
    else:
        result = _get_rankings_core_v2_rpc(req, user, sb)
    items: List[Dict[str, Any]] = []
    for row in (result.get("data") or []):
        if not isinstance(row, dict):
            continue
        status = row.get("effective_status")
        items.append(
            {
                **row,
                "status_resolved": bool(str(status).strip()) if status is not None else False,
            }
        )
    return {"data": items}


@router.get("/rankings/adset-id/{adset_id}/children")
def get_adset_children(
    adset_id: str,
    date_start: str,
    date_stop: str,
    order_by: Optional[str] = None,
    include_leadscore: bool = True,
    pack_ids: Optional[List[str]] = Query(default=None),
    user=Depends(get_current_user),
    include_custom: bool = False,
    # 184: cortes das vigências da economia do lead (também por último). `Annotated` e
    # não `= Query(...)`: chamada direta (os testes) recebe None, não o objeto do Query.
    lead_period_starts: Annotated[Optional[List[str]], Query()] = None,
):
    """Linhas-filhas (um anúncio por ad_id) de um adset_id no período (read model,
    migration 133). Com `pack_ids`, só os packs selecionados.

    SEM mini-série por anúncio (160) — mesma razão da rota por ad_name: a tabela de
    filhos não desenha a série; o modal de um anúncio a busca por
    `/rankings/ad-id/{id}`. Antes desta mudança esta rota devolvia o objeto de série
    com os dados; agora devolve `null`."""
    axis = _axis_5_days(date_stop)
    payload = _entity_payload(
        user, date_start=date_start, date_stop=date_stop, entity="adset_id", entity_id=adset_id,
        pack_ids=pack_ids, group_by="ad_id", include_curve=False, series_days=0,
        include_custom=include_custom,
        lead_period_starts=_lead_period_starts_query(lead_period_starts),
    )
    mql = payload["mql_leadscore_min"]
    items: List[Dict[str, Any]] = []
    for g in payload["groups"]:
        item = _entity_child_item(g, axis, mql, include_leadscore, incluir_serie=False)
        items.append({
            "unique_id": None,
            "account_id": item["account_id"],
            "campaign_id": g.get("campaign_id"),
            "campaign_name": item["campaign_name"],
            "adset_id": g.get("adset_id"),
            "adset_name": item["adset_name"],
            **{k: v for k, v in item.items() if k not in ("account_id", "campaign_name", "adset_name")},
            "ad_count": 1,
        })
    _sort_children(items, order_by)
    return {"data": items}


@router.get("/rankings/adset-id/{adset_id}")
def get_adset_details(
    adset_id: str,
    date_start: str,
    date_stop: str,
    pack_ids: Optional[List[str]] = Query(default=None),
    user=Depends(get_current_user),
    include_custom: bool = False,
    # 184: cortes das vigências da economia do lead (também por último). `Annotated` e
    # não `= Query(...)`: chamada direta (os testes) recebe None, não o objeto do Query.
    lead_period_starts: Annotated[Optional[List[str]], Query()] = None,
):
    """Detalhe de um adset_id no período, com série de 5 dias (read model, migration
    133). `conversions` aqui SEM prefixo e só as conversões da Meta — contrato
    histórico desta rota. Com `pack_ids`, só os packs selecionados."""
    axis = _axis_5_days(date_stop)
    payload = _entity_payload(
        user, date_start=date_start, date_stop=date_stop, entity="adset_id", entity_id=adset_id,
        pack_ids=pack_ids, group_by="entity", include_curve=False, series_days=5,
        include_custom=include_custom,
        lead_period_starts=_lead_period_starts_query(lead_period_starts),
    )
    g = EP.single_group(payload)
    if g is None:
        raise HTTPException(status_code=404, detail=f"Adset ID {adset_id} não encontrado no período especificado")
    mql = payload["mql_leadscore_min"]
    t = EP.totals_of(g)
    d = EP.derived_of(t)
    adset_name = g.get("adset_name")
    return {
        "account_id": g.get("account_id"),
        "campaign_id": g.get("campaign_id"),
        "campaign_name": g.get("campaign_name"),
        "adset_id": adset_id,
        "adset_name": adset_name,
        "ad_id": None,
        "ad_name": adset_name or adset_id,
        "impressions": t["impressions"],
        "clicks": t["clicks"],
        "inline_link_clicks": t["inline_link_clicks"],
        "spend": t["spend"],
        "lpv": t["lpv"],
        "plays": t["plays"],
        "video_total_thruplays": t["thruplays"],
        "hook": d["hook"],
        "ctr": d["ctr"],
        "connect_rate": d["connect_rate"],
        "cpm": d["cpm"],
        "website_ctr": d["website_ctr"],
        "leadscore_values": t["leadscore_values"],
        **_lead_period_field(t, True),
        "custom_histograms": t["custom_histograms"],
        "conversions": EP.plain_conversions_of((g.get("totals") or {}).get("conversions")),
        "ad_count": int(g.get("ad_count") or 0),
        "thumbnail": None,
        "series": EP.series_of(g, axis, mql, plain_conversions=True),
    }


@router.get("/rankings/ad-id/{ad_id}")
def get_ad_details(
    ad_id: str,
    date_start: str,
    date_stop: str,
    pack_ids: Optional[List[str]] = Query(default=None),
    user=Depends(get_current_user),
    include_custom: bool = False,
    # 184: cortes das vigências da economia do lead (também por último). `Annotated` e
    # não `= Query(...)`: chamada direta (os testes) recebe None, não o objeto do Query.
    lead_period_starts: Annotated[Optional[List[str]], Query()] = None,
):
    """Detalhe de um ad_id no período, com série de 5 dias e curva de retenção (read
    model, migration 133). Com `pack_ids`, só os packs selecionados."""
    axis = _axis_5_days(date_stop)
    payload = _entity_payload(
        user, date_start=date_start, date_stop=date_stop, entity="ad_id", entity_id=ad_id,
        pack_ids=pack_ids, group_by="entity", include_curve=True, series_days=5,
        include_custom=include_custom,
        lead_period_starts=_lead_period_starts_query(lead_period_starts),
    )
    g = EP.single_group(payload)
    if g is None:
        raise HTTPException(status_code=404, detail=f"Ad ID {ad_id} não encontrado no período especificado")
    mql = payload["mql_leadscore_min"]
    t = EP.totals_of(g)
    d = EP.derived_of(t)
    return {
        "account_id": g.get("account_id"),
        "ad_id": ad_id,
        "ad_name": g.get("ad_name"),
        "campaign_name": g.get("campaign_name"),
        "adset_name": g.get("adset_name"),
        "impressions": t["impressions"],
        "clicks": t["clicks"],
        "inline_link_clicks": t["inline_link_clicks"],
        "spend": t["spend"],
        "lpv": t["lpv"],
        "plays": t["plays"],
        "video_total_thruplays": t["thruplays"],
        "hook": d["hook"],
        "hold_rate": d["hold_rate"],
        "video_watched_p50": d["video_watched_p50"],
        "video_watched_p75": d["video_watched_p75"],
        "ctr": d["ctr"],
        "connect_rate": d["connect_rate"],
        "cpm": d["cpm"],
        "website_ctr": d["website_ctr"],
        "reach": t["reach"],
        "frequency": d["frequency"],
        "conversions": t["conversions"],
        "leadscore_values": t["leadscore_values"],
        **_lead_period_field(t, True),
        "custom_histograms": t["custom_histograms"],
        "thumbnail": _entity_thumbnail(g),
        "video_play_curve_actions": EP.curve_of(g),
        "series": EP.series_of(g, axis, mql),
    }


@router.get("/rankings/ad-id/{ad_id}/creative")
def get_ad_creative(ad_id: str, pack_ids: Optional[str] = None, user=Depends(get_current_user)):
    """Retorna apenas creative e video_ids de um anÃºncio (leve, para uso em player de vÃ­deo).

    Pack COMPARTILHADO: o criativo vive no silo do DONO — ler com o silo do ator
    devolveria vazio e o player nao teria video. So o SILO muda; nao ha credencial
    externa aqui. `viewer` passa: ver o criativo e o que o papel concede.
    """
    _packs = [p.strip() for p in str(pack_ids or "").split(",") if p.strip()] or None
    _scope = resolve_entity_pack_scope(
        user["user_id"], "ad", [ad_id], _packs, roles=("dono", "editor", "viewer"),
    )
    silo_user_id = _scope.owner_id if _scope else user["user_id"]
    sb = get_supabase_service() if (_scope and _scope.is_guest) else get_supabase_for_user(user["token"])
    try:
        select_fields = "creative,adcreatives_videos_ids,creative_video_id,primary_video_id,media_type,thumbnail_url,video_owner_page_id"
        try:
            ads_res = sb.table("ads").select(select_fields).eq("user_id", silo_user_id).eq("ad_id", ad_id).limit(1).execute()
        except Exception as select_error:
            if "primary_video_id" not in str(select_error) and "media_type" not in str(select_error):
                raise
            ads_res = sb.table("ads").select("creative,adcreatives_videos_ids,creative_video_id,thumbnail_url,video_owner_page_id").eq("user_id", silo_user_id).eq("ad_id", ad_id).limit(1).execute()
        if ads_res.data and len(ads_res.data) > 0:
            ad_row = ads_res.data[0]
            creative = ad_row.get("creative") or {}
            oss = creative.get("object_story_spec") or {}
            asset_feed = creative.get("asset_feed_spec") or {}
            videos = asset_feed.get("videos") if isinstance(asset_feed, dict) else []
            derived_video_ids = []
            for candidate in [
                ad_row.get("primary_video_id"),
                *(ad_row.get("adcreatives_videos_ids") or []),
                creative.get("video_id"),
                ad_row.get("creative_video_id"),
                (oss.get("video_data") or {}).get("video_id") if isinstance(oss, dict) else None,
                (oss.get("link_data") or {}).get("video_id") if isinstance(oss, dict) else None,
            ]:
                candidate_str = str(candidate or "").strip()
                if candidate_str and candidate_str not in derived_video_ids:
                    derived_video_ids.append(candidate_str)
            if isinstance(videos, list):
                for video in videos:
                    if isinstance(video, dict):
                        candidate_str = str(video.get("video_id") or "").strip()
                        if candidate_str and candidate_str not in derived_video_ids:
                            derived_video_ids.append(candidate_str)
            if not creative.get("video_id") and derived_video_ids:
                creative["video_id"] = derived_video_ids[0]
            if not creative.get("actor_id") and isinstance(oss, dict):
                actor_id = str(oss.get("page_id") or oss.get("instagram_actor_id") or "").strip()
                if actor_id:
                    creative["actor_id"] = actor_id
            primary_video_id = str(ad_row.get("primary_video_id") or "").strip()
            if not primary_video_id and derived_video_ids:
                primary_video_id = derived_video_ids[0]
            media_type = str(ad_row.get("media_type") or "").strip()
            if not media_type:
                media_type = resolve_media_type(
                    {
                        **ad_row,
                        "creative": creative,
                        "primary_video_id": primary_video_id,
                        "adcreatives_videos_ids": derived_video_ids,
                    },
                    primary_video_id,
                )
            return {
                "creative": creative,
                "adcreatives_videos_ids": derived_video_ids,
                "creative_video_id": ad_row.get("creative_video_id"),
                "primary_video_id": primary_video_id or None,
                "media_type": media_type,
                "video_owner_page_id": ad_row.get("video_owner_page_id"),
            }
        return {"creative": {}, "adcreatives_videos_ids": [], "primary_video_id": None, "media_type": "unknown"}
    except Exception as e:
        logger.warning(f"Erro ao buscar creative para ad_id={ad_id}: {e}")
        return {"creative": {}, "adcreatives_videos_ids": [], "primary_video_id": None, "media_type": "unknown"}


@router.get("/rankings/ad-id/{ad_id}/history")
def get_ad_history(
    ad_id: str,
    date_start: str,
    date_stop: str,
    pack_ids: Optional[List[str]] = Query(default=None),
    user=Depends(get_current_user)
):
    """Histórico diário de um anúncio: um objeto por dia do período (dias sem dado =
    zeros). Read model, migration 133. Com `pack_ids`, só os packs selecionados."""
    axis = _axis_date_range(date_start, date_stop)
    payload = _entity_payload(
        user, date_start=date_start, date_stop=date_stop, entity="ad_id", entity_id=ad_id,
        pack_ids=pack_ids, group_by="entity", include_curve=False, series_days=None,
    )
    return {"data": EP.history_rows(EP.single_group(payload), axis, payload["mql_leadscore_min"])}


@router.get("/rankings/ad-name/{ad_name:path}/history")
def get_ad_name_history(
    ad_name: str,
    date_start: str,
    date_stop: str,
    pack_ids: Optional[List[str]] = Query(default=None),
    user=Depends(get_current_user)
):
    """Histórico diário agregado por ad_name: um objeto por dia do período (dias sem
    dado = zeros). Read model, migration 133. Com `pack_ids`, só os packs selecionados."""
    axis = _axis_date_range(date_start, date_stop)
    payload = _entity_payload(
        user, date_start=date_start, date_stop=date_stop, entity="ad_name", entity_id=ad_name,
        pack_ids=pack_ids, group_by="entity", include_curve=False, series_days=None,
    )
    return {"data": EP.history_rows(EP.single_group(payload), axis, payload["mql_leadscore_min"])}


@router.get("/packs")
def list_packs(user=Depends(get_current_user), include_ads: bool = Query(default=False)):
    """Lista todos os packs do usuÃ¡rio do Supabase.
    
    Args:
        include_ads: Se True, tambÃ©m busca os ads de cada pack (pode ser lento)
    """
    try:
        packs = supabase_repo.list_packs(user["token"], user["user_id"])
        
        # Garantir que todos os packs tenham stats calculados
        # Se stats estiver ausente, vazio ou invÃ¡lido, calcular dinamicamente
        for pack in packs:
            pack_id = pack.get("id")
            if not pack_id:
                continue

            # Packs compartilhados chegam DEPOIS deste loop (list_shared_packs),
            # mas o guard fica: recompute de stats aqui roda no silo do ATOR e,
            # para pack alheio, produziria stats vazias.
            if pack.get("shared_role"):
                continue

            stats = pack.get("stats")
            # Verificar se stats estÃ¡ ausente, None, vazio ou invÃ¡lido
            if not stats or not isinstance(stats, dict) or len(stats) == 0 or stats.get("totalSpend") is None:
                # Calcular stats essenciais dinamicamente (fallback para packs legados)
                calculated_stats = supabase_repo.calculate_pack_stats_essential(
                    user["token"],
                    pack_id,
                    user_id=user["user_id"]
                )
                if calculated_stats:
                    # Atualizar pack com stats calculados
                    pack["stats"] = calculated_stats
                    # Salvar stats no banco para prÃ³ximas consultas
                    try:
                        supabase_repo.update_pack_stats(
                            user["token"],
                            pack_id,
                            calculated_stats,
                            user_id=user["user_id"]
                        )
                        logger.info(f"[LIST_PACKS] Stats calculados e salvos para pack {pack_id}")
                    except Exception as update_error:
                        logger.warning(f"[LIST_PACKS] Erro ao salvar stats do pack {pack_id}: {update_error}")
                        # Continuar mesmo se falhar ao salvar - stats jÃ¡ estÃ£o no pack
        
        # P3.7: packs COMPARTILHADOS com o ator entram na lista, anotados com
        # shared_role e shared_owner_name. Best-effort: falha aqui nao pode
        # derrubar a lista dos packs proprios.
        try:
            shared = supabase_repo.list_shared_packs(user["user_id"])
        except Exception as e:
            logger.warning(f"[LIST_PACKS] Falha ao listar packs compartilhados: {e}")
            shared = []
        if shared:
            packs = packs + shared

        # Quem esta atualizando cada pack, resolvido em NOME. Fica aqui (e nao no
        # repo) para cobrir proprios e compartilhados numa passada so. Sem pack
        # atualizando, nao custa nada.
        supabase_repo.attach_refresh_actor_names(packs, user["user_id"])

        # Se solicitado, buscar ads para cada pack
        if include_ads:
            packs_with_ads = []
            for pack in packs:
                if pack.get("shared_role"):
                    # Silo do DONO, service role — o JWT do ator nao passa na RLS.
                    ads = supabase_repo.get_ads_for_pack(
                        None, pack, pack.get("user_id"), sb_client=get_supabase_service()
                    )
                else:
                    ads = supabase_repo.get_ads_for_pack(user["token"], pack, user["user_id"])
                pack["ads"] = ads
                packs_with_ads.append(pack)
            return {"success": True, "packs": packs_with_ads}

        # `ad_ids` fica de fora quando o cliente nao pediu os ads. O `select("*")`
        # do repo traz o array inteiro, e ele e o peso morto da lista: medido em
        # 2026-08-26, 6 packs = 504 kB, dos quais ~425 kB eram ad_ids (ate 5.701
        # ids por pack). O frontend nunca le `pack.ad_ids` desta lista — o store
        # copia campos explicitos e o contador de anuncios vem de `stats.uniqueAds`.
        # Esta lista e carregada em TODA pagina do app, nao so no Manager.
        for pack in packs:
            if isinstance(pack, dict):
                pack.pop("ad_ids", None)

        return {"success": True, "packs": packs}
    except Exception as e:
        logger.exception(f"Erro ao listar packs: {e}")
        raise HTTPException(status_code=500, detail=f"Erro ao listar packs: {str(e)}")


@router.get("/packs/{pack_id}")
def get_pack(pack_id: str, user=Depends(get_current_user), include_ads: bool = Query(default=True)):
    """Busca um pack especÃ­fico do Supabase.
    
    Args:
        include_ads: Se True, tambÃ©m busca os ads do pack (padrÃ£o: True)
    """
    try:
        pack = supabase_repo.get_pack(user["token"], pack_id, user["user_id"])
        shared_access = None
        if not pack:
            # Nao e do ator: pode ser COMPARTILHADO. Qualquer papel le; sem
            # acesso, o assert responde 404 (nao confirma existencia).
            shared_access = assert_pack_role(
                user["user_id"], pack_id, roles=("dono", "editor", "viewer")
            )
            pack = supabase_repo.get_pack(
                None, pack_id, shared_access.owner_id, sb_client=get_supabase_service()
            )
            if not pack:
                raise HTTPException(status_code=404, detail="Pack nÃ£o encontrado")
            pack["shared_role"] = shared_access.role
        
        # Garantir que o pack tenha stats calculados
        # Se stats estiver ausente, vazio ou invÃ¡lido, calcular dinamicamente
        stats = pack.get("stats")
        if not stats or not isinstance(stats, dict) or len(stats) == 0 or stats.get("totalSpend") is None:
            # Calcular stats essenciais dinamicamente (fallback para packs legados)
            _silo = shared_access.owner_id if shared_access else user["user_id"]
            _svc = get_supabase_service() if shared_access else None
            calculated_stats = supabase_repo.calculate_pack_stats_essential(
                None if shared_access else user["token"],
                pack_id,
                user_id=_silo,
                sb_client=_svc,
            )
            if calculated_stats:
                # Atualizar pack com stats calculados
                pack["stats"] = calculated_stats
                # Salvar stats no banco para prÃ³ximas consultas
                try:
                    supabase_repo.update_pack_stats(
                        None if shared_access else user["token"],
                        pack_id,
                        calculated_stats,
                        user_id=_silo,
                        sb_client=_svc,
                    )
                    logger.info(f"[GET_PACK] Stats calculados e salvos para pack {pack_id}")
                except Exception as update_error:
                    logger.warning(f"[GET_PACK] Erro ao salvar stats do pack {pack_id}: {update_error}")
                    # Continuar mesmo se falhar ao salvar - stats jÃ¡ estÃ£o no pack
        
        # Buscar ads se solicitado (no silo do dono quando compartilhado)
        if include_ads:
            if shared_access:
                ads = supabase_repo.get_ads_for_pack(
                    None, pack, shared_access.owner_id, sb_client=get_supabase_service()
                )
            else:
                ads = supabase_repo.get_ads_for_pack(user["token"], pack, user["user_id"])
            pack["ads"] = ads

        # Mesmo tratamento da listagem: o uuid do ator nao vai para o cliente, so
        # o nome — e nulo quando o ator e o proprio leitor.
        supabase_repo.attach_refresh_actor_names([pack], user["user_id"])

        return {"success": True, "pack": pack}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao buscar pack {pack_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Erro ao buscar pack: {str(e)}")


@router.get("/packs/{pack_id}/thumbnail-cache")
def get_pack_thumbnail_cache(pack_id: str, user=Depends(get_current_user)):
    """Busca apenas o patch de thumbnails Storage dos ads de um pack."""
    try:
        pack = supabase_repo.get_pack(user["token"], pack_id, user["user_id"])
        if not pack:
            raise HTTPException(status_code=404, detail="Pack nÃƒÂ£o encontrado")

        thumbnails = supabase_repo.get_pack_thumbnail_cache(user["token"], pack, user["user_id"])
        ready_count = sum(1 for thumb in thumbnails if thumb.get("thumb_storage_path"))
        total = len(thumbnails)
        return {
            "success": True,
            "pack_id": pack_id,
            "thumbnails": thumbnails,
            "ready": total > 0 and ready_count == total,
            "ready_count": ready_count,
            "total": total,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao buscar thumbnail cache do pack {pack_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Erro ao buscar thumbnail cache: {str(e)}")


@router.delete("/packs/{pack_id}")
def delete_pack(
    pack_id: str,
    request: DeletePackRequest = Body(...),
    user=Depends(get_current_user)
):
    """Deleta um pack e todos os dados relacionados (ads e ad_metrics) em cascata.

    O DONO, ou o EDITOR de uma pasta compartilhada onde o pack mora (migration 181:
    na pasta, o editor tem o poder do dono — decisao de produto, com o registro no
    feed abaixo como a resposta de quem apagou). Editor por convite direto e viewer
    recebem 403 — para sair do pack, o convidado usa DELETE /pack-shares/{pack_id}/me.
    Os grants somem junto via ON DELETE CASCADE.
    """
    try:
        access = assert_owner_powers(user["user_id"], pack_id)
        deleted_name = _pack_name_snapshot(pack_id)
        result = supabase_repo.delete_pack(
            user["token"],
            pack_id=pack_id,
            ad_ids=request.ad_ids or [],  # Opcional, backend busca do pack se nÃ£o fornecido
            # Os dados vivem no silo do DONO; o editor da pasta apaga por service role
            # (a RLS de packs so deixa o proprio dono), ja autorizado acima.
            user_id=access.owner_id,
            sb_client=None if access.role == "dono" else get_supabase_service(),
        )

        # Autoria (P3.5). O pack acabou de sumir para todos os membros — esta e a
        # unica linha que sobra explicando por que. Por isso pack_action_log NAO
        # tem foreign key: um ON DELETE CASCADE apagaria a resposta junto.
        pack_action_log.log_pack_action(
            action=pack_action_log.ACTION_PACK_DELETE,
            actor_id=str(user["user_id"]), actor_role=access.role, owner_id=access.owner_id,
            pack_ids=[pack_id], pack_name=deleted_name,
            target_type="pack", target_ids=[pack_id],
            detail={"ads_deleted": result.get("ads_deleted", 0)},
        )

        return {
            "success": True,
            "pack_id": pack_id,
            "stats": {
                "pack_deleted": result.get("pack_deleted", False),
                "ads_deleted": result.get("ads_deleted", 0),
                "metrics_deleted": result.get("metrics_deleted", 0),
                "storage_thumbs_candidates": result.get("storage_thumbs_candidates", 0),
                "storage_thumbs_deleted": result.get("storage_thumbs_deleted", 0),
                "storage_thumbs_kept": result.get("storage_thumbs_kept", 0),
            }
        }
    except HTTPException:
        # 404/403 do assert_pack_role passam intactos — o except generico abaixo
        # os converteria em 500 e vazaria a distincao no texto do erro.
        raise
    except Exception as e:
        logger.exception(f"Erro ao deletar pack {pack_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Erro ao deletar pack: {str(e)}")


@router.patch("/packs/{pack_id}/auto-refresh")
def update_pack_auto_refresh(
    pack_id: str,
    request: UpdatePackAutoRefreshRequest = Body(...),
    user=Depends(get_current_user)
):
    """Atualiza o campo auto_refresh de um pack. Escrevem dono e editor."""
    try:
        access = assert_pack_role(user["user_id"], pack_id)  # dono|editor; viewer -> 403

        supabase_repo.update_pack_auto_refresh(
            pack_id,
            request.auto_refresh,
            actor_id=user["user_id"],
        )
        pack_action_log.log_pack_action(
            action=pack_action_log.ACTION_PACK_AUTO_REFRESH,
            actor_id=str(user["user_id"]), actor_role=access.role, owner_id=access.owner_id,
            pack_ids=[pack_id], target_type="pack", target_ids=[pack_id],
            detail={"to": bool(request.auto_refresh)},
        )

        return {
            "success": True,
            "pack_id": pack_id,
            "auto_refresh": request.auto_refresh
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao atualizar auto_refresh do pack {pack_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Erro ao atualizar auto_refresh: {str(e)}")


@router.patch("/packs/{pack_id}/judgment")
def update_pack_judgment(
    pack_id: str,
    request: UpdatePackJudgmentRequest = Body(...),
    user=Depends(get_current_user)
):
    """Define o criterio de julgamento de um pack.

    Semantica:
      - campo ausente no body -> nao mexe
      - campo com valor null  -> limpa (fica NAO DEFINIDO; MQL/CPMQL indisponiveis)
      - campo com valor       -> define

    Escrevem dono e editor. Viewer recebe 403.
    """
    try:
        access = assert_pack_role(user["user_id"], pack_id)  # dono|editor; viewer -> 403

        # exclude_unset preserva a distincao entre "nao enviado" e "enviado como null".
        fields = request.model_dump(exclude_unset=True)
        if not fields:
            raise HTTPException(status_code=400, detail="Nenhum campo de julgamento enviado")
        fields = _validate_judgment_fields(fields)

        # Depois da validacao barata: corpo invalido nao paga a ida ao banco.
        # Dono unico (186/187): o que a pasta define nao muda pelo pack. Mandar o MESMO
        # valor passa (a tela manda o formulario inteiro); mudar um campo travado e 409.
        governor = folders_judgment.pack_governors(user, [pack_id]).get(pack_id)
        if governor and (governor.get("full") or folders_judgment.locked_field_changed(fields, governor["judgment"])):
            raise HTTPException(status_code=409, detail=folders_judgment.governor_message(governor))
        if governor:
            fields = folders_judgment.with_locked_events(fields, governor["judgment"])

        supabase_repo.update_pack_judgment(pack_id, fields, user["user_id"])

        # Autoria (P3.5). Julgamento muda o VEREDITO que o time inteiro le — o
        # mesmo anuncio passa de bom a ruim sem que nenhum numero da Meta mude.
        # Quem mexeu no corte e a primeira pergunta quando isso acontece.
        pack_action_log.log_pack_action(
            action=pack_action_log.ACTION_PACK_JUDGMENT,
            actor_id=str(user["user_id"]), actor_role=access.role, owner_id=access.owner_id,
            pack_ids=[pack_id], target_type="pack", target_ids=[pack_id],
            detail=fields,
        )

        return {"success": True, "pack_id": pack_id, "judgment": fields}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao atualizar julgamento do pack {pack_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Erro ao atualizar julgamento: {str(e)}")


class JudgmentGovernorsRequest(BaseModel):
    pack_ids: List[str] = Field(default_factory=list, max_length=BULK_JUDGMENT_MAX_PACKS)


@router.post("/packs/judgment-governors")
def get_judgment_governors(request: JudgmentGovernorsRequest = Body(...), user=Depends(get_current_user)):
    """Quais destes packs tem o criterio definido por uma pasta (dono unico, migration 186) ou por um preset (217).

    {governors: {pack_id: {folder_name, judgment}}} so com os packs governados (judgment =
    o que a pasta define, ou seja, os campos travados no pack). Serve a telas
    que mostram o valor do criterio travado (ex.: o corte de MQL no modal da planilha)."""
    pack_ids = list(dict.fromkeys(str(p).strip() for p in request.pack_ids if str(p or "").strip()))
    return {"governors": folders_judgment.pack_governors(user, pack_ids)}


@router.post("/packs/bulk-judgment")
def update_pack_judgment_bulk(
    request: BulkPackJudgmentRequest = Body(...),
    user=Depends(get_current_user),
):
    """Aplica os mesmos criterios de julgamento a N packs (acao em massa da Biblioteca).

    Semantica por campo, igual ao PATCH de um pack: ausente -> nao mexe; null ->
    limpa; valor -> define. `target_cpr` e patch por evento (ver o modelo).

    Papel resolvido por pack numa chamada so: dono e editor recebem; viewer e pack
    sem acesso voltam como `skipped` (nunca 403 no lote inteiro — o resto segue).
    Pack que falhar ao gravar volta como `failed` e nao derruba os demais.
    """
    pack_ids = list(dict.fromkeys(str(p).strip() for p in (request.pack_ids or []) if str(p or "").strip()))
    if not pack_ids and not request.folder_id:
        raise HTTPException(status_code=400, detail="Nenhum pack informado")
    if len(pack_ids) > BULK_JUDGMENT_MAX_PACKS:
        raise HTTPException(status_code=400, detail=f"No máximo {BULK_JUDGMENT_MAX_PACKS} packs por vez.")

    fields = request.model_dump(exclude_unset=True)
    fields.pop("pack_ids", None)
    folder_id = fields.pop("folder_id", None)
    # Patch sem eventos nao e "limpe tudo" (isso e `target_cpr: null`): sem esta
    # linha, `{}` fundia com nada e gravava null nas metas de todos os packs.
    if fields.get("target_cpr") == {}:
        fields.pop("target_cpr")
    if not fields:
        raise HTTPException(status_code=400, detail="Nenhum campo de julgamento enviado")
    # Valida UMA vez: a economia do lead e o mesmo documento para todos.
    fields = _validate_judgment_fields(fields, target_removal=True)

    actor_id = str(user["user_id"])
    results: List[Dict[str, Any]] = []
    if folder_id:
        # Acao da PASTA. Tudo conferido ANTES de gravar qualquer pack:
        #  - papel na pasta (403/404 sai daqui);
        #  - os packs sao os que a pasta governa, calculados pelo servidor — a lista do
        #    navegador nao e confiavel (migration 187). Pack compartilhado que quem recebeu
        #    arquivou ali fica de fora: o criterio dele e da pasta do dono;
        #  - nenhum ancestral pode ja definir (dono unico, 186).
        #  - pack compartilhado dentro da pasta (ou subpastas) impede a pasta de definir criterio:
        #    recusar AGORA, antes de gravar nos packs, e nao so no save da pasta, la no fim.
        governed = folders_judgment.folder_judgment_targets(user["token"], str(folder_id))
        #  - pasta vinculada a preset (217): o critério inteiro é do preset; nada muda aqui.
        linked = folders_judgment.folder_preset(str(folder_id), actor_id)
        if linked:
            raise HTTPException(status_code=409, detail=folders_judgment.governor_message({"preset_id": linked["id"], "preset_name": linked["name"]}))
        governed_set = set(governed)
        results = [
            {"pack_id": pid, "status": "skipped", "reason": "not_in_folder"}
            for pid in pack_ids if pid not in governed_set
        ]
        if governed:
            applied = apply_judgment_to_packs(actor_id, governed, fields)
            # A pasta passa a mandar nestes packs: vinculo com preset neles nao vale mais (217).
            folders_judgment.unlink_packs([r["pack_id"] for r in applied if r.get("status") == "updated"])
            results = applied + results
    else:
        # Selecao de packs: nos governados por pasta, so os campos que a pasta NAO define.
        governors = folders_judgment.pack_governors(user, pack_ids)
        free = [pid for pid in pack_ids if pid not in governors]
        if free:
            results = apply_judgment_to_packs(actor_id, free, fields)
        # Agrupa por "o que sobra" para gravar cada grupo de uma vez (com o mesmo patch).
        groups: Dict[str, Tuple[Dict[str, Any], List[str]]] = {}
        for pid in pack_ids:
            if pid not in governors:
                continue
            # Preset (direto ou pela pasta) manda no critério inteiro: nada sobra para o pack.
            rest = {} if governors[pid].get("full") else folders_judgment.strip_locked_fields(fields, governors[pid]["judgment"])
            if not rest:
                g = governors[pid]
                if g.get("preset_id"):
                    results.append({"pack_id": pid, "status": "skipped", "reason": "preset", "preset_name": g.get("preset_name")})
                else:
                    results.append({"pack_id": pid, "status": "skipped", "reason": "folder", "folder_name": g["folder_name"]})
                continue
            key = json.dumps(rest, sort_keys=True, default=str)
            groups.setdefault(key, (rest, []))[1].append(pid)
        for rest, ids in groups.values():
            for r in apply_judgment_to_packs(actor_id, ids, rest):
                if r.get("status") == "updated":
                    r["partial"] = "folder"
                results.append(r)

    # Acao no menu de uma PASTA: alem de copiar nos packs de hoje, a pasta guarda o
    # criterio para os que entrarem depois. O que ja foi aplicado nao desfaz se isso falhar.
    folder_saved: Optional[bool] = None
    if folder_id:
        try:
            folders_judgment.save_folder_judgment(user["token"], str(folder_id), fields)
            folder_saved = True
        except HTTPException:
            raise
        except Exception:
            logger.exception("[PACK_JUDGMENT_BULK] Packs gravados, mas a pasta %s nao guardou o criterio", folder_id)
            folder_saved = False
    return {"results": results, "folder_saved": folder_saved}


def apply_judgment_to_packs(actor_id: str, pack_ids: List[str], fields: Dict[str, Any], *, replace_targets: bool = False) -> List[Dict[str, Any]]:
    """Grava `fields` (ja validados) nos packs em que o ator e dono ou editor.

    `replace_targets` (preset, 217): o mapa de CPR alvo SUBSTITUI o do pack, em vez de
    ser patch por evento — evento que o preset nao tem sai do pack.

    Compartilhado pela acao em massa e pela heranca de pasta (`folders_judgment`).
    Viewer / sem acesso voltam como `skipped`; falha de gravacao como `failed`.
    """
    try:
        roles = resolve_pack_roles(actor_id, pack_ids)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("[PACK_JUDGMENT_BULK] Falha ao resolver papeis: %s", e)
        raise HTTPException(status_code=500, detail="Erro ao verificar acesso aos packs")

    writable = [pid for pid in pack_ids if roles.get(pid) and roles[pid].role in ("dono", "editor")]

    # Patch por evento precisa do mapa atual de cada pack. So quando ha patch
    # (dict nao vazio); `target_cpr: null` limpa sem ler nada.
    target_patch = fields.get("target_cpr") if isinstance(fields.get("target_cpr"), dict) and not replace_targets else None
    current_targets: Dict[str, Any] = {}
    if target_patch and writable:
        try:
            current_targets = supabase_repo.get_packs_target_cpr(writable)
        except Exception as e:
            logger.exception("[PACK_JUDGMENT_BULK] Falha ao ler metas atuais: %s", e)
            raise HTTPException(status_code=500, detail="Erro ao ler as metas atuais dos packs")

    results: List[Dict[str, Any]] = []
    done_by_group: Dict[Tuple[str, str], List[str]] = {}
    for pack_id in pack_ids:
        access = roles.get(pack_id)
        if access is None:
            results.append({"pack_id": pack_id, "status": "skipped", "reason": "no_access"})
            continue
        if access.role not in ("dono", "editor"):
            results.append({"pack_id": pack_id, "status": "skipped", "reason": "viewer"})
            continue

        pack_fields = dict(fields)
        if target_patch is not None:
            pack_fields["target_cpr"] = _merge_target_cpr(current_targets.get(pack_id), target_patch)
        try:
            supabase_repo.update_pack_judgment(pack_id, pack_fields, actor_id)
            done_by_group.setdefault((access.owner_id, access.role), []).append(pack_id)
            results.append({"pack_id": pack_id, "status": "updated", "judgment": pack_fields})
        except Exception:
            logger.exception("[PACK_JUDGMENT_BULK] Erro ao gravar o pack %s", pack_id)
            results.append({"pack_id": pack_id, "status": "failed", "error": "Erro ao salvar os critérios deste pack."})

    # Autoria (P3.5): uma linha por silo/papel — o historico de cada dono so
    # recebe os packs dele. O detalhe e o que foi pedido (o patch), nao o mapa
    # resultante de cada pack.
    for (owner_id, role), ids in done_by_group.items():
        pack_action_log.log_pack_action(
            action=pack_action_log.ACTION_PACK_JUDGMENT,
            actor_id=actor_id, actor_role=role, owner_id=owner_id,
            pack_ids=ids, target_type="pack", target_ids=ids,
            detail={**fields, "bulk": True},
        )

    logger.info(
        "[PACK_JUDGMENT_BULK] %d packs por %s: %s — campos=%s",
        len(pack_ids), actor_id,
        {s: sum(1 for r in results if r["status"] == s) for s in ("updated", "skipped", "failed")},
        sorted(fields),
    )
    return results


@router.get("/packs/{pack_id}/activity")
def get_pack_activity(
    pack_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    before: Optional[str] = Query(default=None, description="created_at ISO — pagina para tras"),
    actor_id: Optional[str] = Query(default=None),
    user=Depends(get_current_user),
):
    """Historico de acoes de um pack — quem fez o que (P3.5).

    QUALQUER membro le, viewer inclusive. Todos ja veem os EFEITOS das acoes (o
    anuncio pausado, o corte de MQL novo); esconder o AUTOR nao protegeria nada
    e so transformaria "quem mexeu nisso?" numa pergunta para o suporte.

    Leitura por service role porque a tabela nao tem policy — o guarda e o
    assert_pack_role acima, na aplicacao, como todo o resto da P3.6.
    """
    try:
        assert_pack_role(user["user_id"], pack_id, roles=("dono", "editor", "viewer"))

        sb = get_supabase_service()
        query = (
            sb.table("pack_action_log")
            .select("id,created_at,actor_id,actor_role,action,target_type,target_ids,"
                    "target_count,detail,status,error,pack_name")
            .overlaps("pack_ids", [pack_id])
            .order("created_at", desc=True)
            .limit(limit)
        )
        if before:
            query = query.lt("created_at", before)
        if actor_id:
            query = query.eq("actor_id", actor_id)

        rows = query.execute().data or []

        # Nome de quem agiu: auth.users nao e exposta ao PostgREST, mesma RPC que
        # a lista de membros usa. Nome e enfeite — falha nao derruba o feed.
        names: Dict[str, str] = {}
        actor_ids = sorted({str(r.get("actor_id")) for r in rows if r.get("actor_id")})
        if actor_ids:
            try:
                res = sb.rpc("lookup_users_by_ids", {"p_user_ids": actor_ids}).execute()
                for row in (res.data or []):
                    if isinstance(row, dict) and row.get("user_id"):
                        names[str(row["user_id"])] = row.get("display_name") or ""
            except Exception as e:
                logger.warning("[PACK_ACTIVITY] Falha ao resolver nomes: %s", e)

        for r in rows:
            r["actor_name"] = names.get(str(r.get("actor_id")), "") or None

        return {
            "pack_id": pack_id,
            "entries": rows,
            # Cursor explicito em vez de offset: o feed cresce pelo topo, e um
            # offset paginaria errado assim que uma acao nova entrasse.
            "next_before": (rows[-1].get("created_at") if len(rows) == limit else None),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro ao listar atividade do pack {pack_id}: {e}")
        raise HTTPException(status_code=500, detail="Erro ao listar atividade do pack")


@router.get("/packs/{pack_id}/date-range/preview")
def preview_pack_date_range(
    pack_id: str,
    date_start: str,
    date_stop: str,
    user=Depends(get_current_user),
):
    """O que SAI do pack se o período virar [date_start, date_stop]. Só leitura.

    Alimenta o aviso do diálogo ("X dias saem, somando R$ Y") antes de confirmar.
    Conta o dado real, não a janela declarada: existem linhas fora da janela do
    próprio pack (847 no mapa em produção, medido na 146) e elas também saem.

    Só o DONO (ou o editor da pasta compartilhada onde o pack está, que age como
    ele — 181): o período define o que o pack é, como o nome.
    """
    try:
        access = assert_owner_powers(user["user_id"], pack_id)
        try:
            date.fromisoformat(date_start)
            date.fromisoformat(date_stop)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Datas inválidas. Use formato YYYY-MM-DD.")

        return {
            "success": True,
            "pack_id": pack_id,
            **supabase_repo.pack_trim_preview(pack_id, access.owner_id, date_start, date_stop),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Erro na prévia de período do pack {pack_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Erro ao calcular a prévia: {str(e)}")


@router.patch("/packs/{pack_id}/name")
def update_pack_name(
    pack_id: str,
    request: UpdatePackNameRequest = Body(...),
    user=Depends(get_current_user)
):
    """Atualiza o nome de um pack. O DONO, ou o editor da pasta compartilhada onde o
    pack esta (181: na pasta, o editor age como o dono).

    Nome e IDENTIDADE, nao conteudo: renomear muda como o time inteiro encontra
    o pack — mesma classe de acao que apagar. Editor por convite DIRETO calibra o
    pack (julgamento, auto-refresh); nao redefine quem ele e.
    """
    try:
        access = assert_owner_powers(user["user_id"], pack_id)

        if not request.name or not request.name.strip():
            raise HTTPException(status_code=400, detail="Nome do pack nÃ£o pode ser vazio")

        previous_name = _pack_name_snapshot(pack_id)
        supabase_repo.update_pack_name(
            pack_id,
            request.name.strip(),
            # Unicidade de nome e por SILO: a do dono, mesmo quando quem renomeia e o
            # editor da pasta.
            actor_id=access.owner_id,
        )
        pack_action_log.log_pack_action(
            action=pack_action_log.ACTION_PACK_RENAME,
            actor_id=str(user["user_id"]), actor_role=access.role, owner_id=access.owner_id,
            pack_ids=[pack_id], pack_name=previous_name,
            target_type="pack", target_ids=[pack_id],
            detail={"from": previous_name, "to": request.name.strip()},
        )

        return {
            "success": True,
            "pack_id": pack_id,
            "name": request.name.strip()
        }
    except HTTPException:
        raise
    except ValueError as e:
        # Tratar erros de validaÃ§Ã£o (nome vazio ou duplicado)
        error_msg = str(e)
        if "jÃ¡ existe" in error_msg.lower() or "already exists" in error_msg.lower():
            raise HTTPException(status_code=409, detail=error_msg)
        raise HTTPException(status_code=400, detail=error_msg)
    except Exception as e:
        logger.exception(f"Erro ao atualizar nome do pack {pack_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Erro ao atualizar nome: {str(e)}")


@router.post("/transcriptions/batch")
def get_transcriptions_batch(
    body: Dict[str, Any],
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Retorna {ad_name: full_text} para uma lista de ad_names. Omite entradas sem transcrição concluída."""
    ad_names = body.get("ad_names", [])
    if not isinstance(ad_names, list) or not ad_names:
        return {}
    ad_names = [str(n).strip() for n in ad_names if n]
    if not ad_names:
        return {}
    # Pack COMPARTILHADO: a transcricao vive no silo do DONO. Leitura => viewer passa.
    _packs = [str(p).strip() for p in (body.get("pack_ids") or []) if str(p or "").strip()] or None
    _scope = resolve_entity_pack_scope(
        user["user_id"], "adname", ad_names, _packs, roles=("dono", "editor", "viewer"),
    )
    if _scope and _scope.is_guest:
        return supabase_repo.get_transcriptions_batch(None, _scope.owner_id, ad_names)
    return supabase_repo.get_transcriptions_batch(user["token"], user["user_id"], ad_names)


@router.get("/transcription")
def get_transcription(
    ad_name: str = Query(None, description="Nome do anÃºncio (alternativa a transcription_id)"),
    transcription_id: str = Query(None, description="ID da transcriÃ§Ã£o (lookup O(1) quando o ad jÃ¡ tem transcription_id)"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    """Retorna a transcriÃ§Ã£o por transcription_id ou ad_name. Exatamente um deve ser fornecido."""
    tid = (transcription_id or "").strip()
    aname = (ad_name or "").strip()
    if tid and aname:
        raise HTTPException(status_code=400, detail="ForneÃ§a apenas transcription_id ou ad_name, nÃ£o ambos")
    if not tid and not aname:
        raise HTTPException(status_code=400, detail="ForneÃ§a transcription_id ou ad_name")

    if tid:
        result = supabase_repo.get_transcription_by_id(user["token"], user["user_id"], tid)
        if not result:
            raise HTTPException(status_code=404, detail=f"TranscriÃ§Ã£o nÃ£o encontrada para id={tid!r}")
    else:
        result = supabase_repo.get_transcription(user["token"], user["user_id"], aname)
        if not result:
            raise HTTPException(status_code=404, detail=f"TranscriÃ§Ã£o nÃ£o encontrada para ad_name={aname!r}")

    return {
        "id": result.get("id"),
        "ad_name": result.get("ad_name"),
        "status": result.get("status"),
        "full_text": result.get("full_text"),
        "timestamped_text": result.get("timestamped_text"),
        "metadata": result.get("metadata"),
        "updated_at": result.get("updated_at"),
    }
