"""MCP do Hookify: as ferramentas do Chat Analista para o Claude/Cursor do cliente.

Protocolo MCP (JSON-RPC 2.0 sobre HTTP, "streamable HTTP" sem sessão): cada POST traz
uma mensagem e volta uma resposta JSON. Sem estado no servidor de propósito: com 4
workers, sessão em memória quebraria na segunda chamada (memória
in_memory_state_multiplied_by_uvicorn_workers). Feito à mão (são 4 métodos) em vez da SDK
`mcp`, que puxaria starlette/pydantic próprios para dentro do backend.

O que muda em relação ao chat interno:
- não há conversa: toda ferramenta recebe `packs` (+ `evento`) e o escopo é aberto e
  fechado a cada chamada, com a mesma RPC do chat (chat_open_scope) — mesmo acesso;
- as regras e o dicionário, que no chat vão no system prompt, saem da ferramenta
  `contexto` (o modelo do cliente chama no começo);
- quem paga a IA é o cliente; aqui só há a cota diária de chamadas (banco).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from app.core import config
from app.core.supabase_retry import with_postgrest_retry
from app.services.chat import criteria as criteria_mod
from app.services.chat import images as images_mod
from app.services.chat import judgment_tool
from app.services.chat import profile as profile_mod
from app.services.chat import prompt as prompt_mod
from app.services.chat import scope as scope_mod
from app.services.chat import tools as chat_tools

logger = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
SERVER_INFO = {"name": "hookify", "title": "Hookify", "version": "1.0.0"}
DAILY_CALL_QUOTA = 300
CONFLICT_CACHE_S = 600
INPUT_LOG_CHARS = 4000          # mcp_calls.input (218)
# Falha nossa, não do pedido: não conta na cota (218). Prefixo do ToolOutcome.error.
_INFRA_ERRORS = ("BUSY", "UNAVAILABLE", "internal:")

INSTRUCTIONS = (
    "Hookify: dados de Meta Ads (gasto, CPR, CPMQL, hook, CTR, retenção, copy, transcrições) dos "
    "packs do usuário. Comece por listar_packs. Se o usuário não disse o pack, use o que o nome "
    "da pergunta identifica sem ambiguidade; senão pergunte qual, mostrando os mais recentes "
    "(nunca escolha sozinho entre vários). Depois chame contexto UMA vez com os packs da "
    "conversa e siga as regras que ele devolve (todo número vem de uma ferramenta, nunca de "
    "cabeça). Use os mesmos packs em todas as chamadas."
)

_PACKS_PROP = {
    "type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": config.CHAT_MAX_PACKS,
    "description": "Ids dos packs (de listar_packs). Os mesmos em toda a conversa.",
}
_EVENTO_PROP = {
    "type": "string",
    "description": "Evento de conversão (um dos listados por `contexto`). Define `resultados` e o CPR. Omita se o usuário não escolheu.",
}

LIST_PACKS = {
    "name": "listar_packs",
    "description": "Packs que o usuário pode analisar (próprios e compartilhados): id, nome e período com dados. Os eventos de conversão de cada pack vêm em `contexto`.",
    "inputSchema": {"type": "object", "properties": {}},
    "annotations": {"readOnlyHint": True},
}
CONTEXT = {
    "name": "contexto",
    "description": (
        "Regras de análise do Hookify, dicionário das métricas e das views, critério de validação "
        "do usuário, o histórico disponível dos packs e um perfil deles (dias com dado, nº de anúncios, gasto, leads, mix de mídia). Chame uma vez no começo da conversa "
        "(e de novo se mudar os packs ou o evento)."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "packs": _PACKS_PROP, "evento": _EVENTO_PROP,
            "inicio": {"type": "string", "description": "AAAA-MM-DD; padrão: últimos 7 dias."},
            "fim": {"type": "string", "description": "AAAA-MM-DD, inclusivo."},
        },
        "required": ["packs"],
    },
    "annotations": {"readOnlyHint": True},
}


class McpError(Exception):
    """Erro do protocolo (vira `error` do JSON-RPC), não da ferramenta."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def tool_list() -> list[dict]:
    out = [LIST_PACKS, CONTEXT]
    # get_images e so do MCP: o chat interno (llm_client) nao recebe imagem.
    for d in [*chat_tools.tool_definitions(), json.loads(json.dumps(images_mod.TOOL_DEFINITION))]:
        schema = d["input_schema"]
        schema["properties"] = {"packs": _PACKS_PROP, "evento": _EVENTO_PROP, **schema.get("properties", {})}
        schema["required"] = ["packs", *[r for r in schema.get("required", []) if r != "packs"]]
        tool = {"name": d["name"], "description": d["description"], "inputSchema": schema,
                "annotations": {"readOnlyHint": True}}
        if d["name"] in UI_TOOLS:
            # Chave aninhada (spec) + a plana, que hosts de antes do GA ainda leem.
            tool["_meta"] = {"ui": {"resourceUri": UI_TOOLS[d["name"]]}, "ui/resourceUri": UI_TOOLS[d["name"]]}
        out.append(tool)
    return out


# ---------------------------------------------------------------------------
# MCP Apps (SEP-1865): a tela que o Claude desenha junto com o resultado
# ---------------------------------------------------------------------------
# Sem sessão, o servidor não guarda se o cliente anunciou io.modelcontextprotocol/ui; manda
# o _meta sempre (cliente sem a extensão ignora e lê o texto, que segue completo).
UI_MIME = "text/html;profile=mcp-app"
UI_LIST_ADS = "ui://hookify/lista-anuncios.html"
UI_TOOLS = {"list_ads": UI_LIST_ADS}
_UI_FILES = {UI_LIST_ADS: Path(__file__).parent / "mcp_ui" / "lista_anuncios.html"}


def _ui_meta() -> dict:
    # Miniaturas vêm do Storage do Supabase: sem declarar a origem, o host bloqueia a imagem.
    origin = "{0.scheme}://{0.netloc}".format(urlsplit(config.SUPABASE_URL or ""))
    return {"ui": {"csp": {"resourceDomains": [origin] if origin != "://" else []}, "prefersBorder": False}}


def ui_resources() -> list[dict]:
    return [{"uri": u, "name": "Lista de anúncios do Hookify", "mimeType": UI_MIME, "_meta": _ui_meta()} for u in _UI_FILES]


def read_ui_resource(uri: str) -> dict:
    path = _UI_FILES.get(uri)
    if path is None:
        raise McpError(-32602, f"Recurso desconhecido: {uri}")
    return {"contents": [{"uri": uri, "mimeType": UI_MIME, "text": path.read_text(encoding="utf-8"), "_meta": _ui_meta()}]}


TOOL_NAMES = frozenset(t["name"] for t in tool_list())


# ---------------------------------------------------------------------------
# Cota e registro
# ---------------------------------------------------------------------------
def _today_start_utc() -> str:
    from app.services.chat.brakes import quota_window
    return quota_window()[0].isoformat()


def calls_today(sb: Any, user_id: str) -> int:
    res = with_postgrest_retry(
        "mcp:calls_today",
        lambda: sb.table("mcp_calls").select("id", count="exact")
        .eq("user_id", user_id).eq("counts_quota", True).gte("created_at", _today_start_utc()).limit(1).execute(),
    )
    return int(res.count or 0)


def log_call(sb: Any, user_id: str, token_id: Optional[str], tool: str, ok: bool, ms: int,
             packs: Optional[int] = None, error: Optional[str] = None,
             input: Optional[str] = None, counts_quota: bool = True) -> None:
    # packs + error (207): sem teto de packs, é aqui que se conta estouro de tempo (57014) por nº de packs.
    # input (218): o que foi pedido (SQL, colunas, período), para achar a pergunta lenta e a ferramenta que falta.
    try:
        sb.table("mcp_calls").insert({"user_id": user_id, "token_id": token_id, "tool": tool[:80],
                                      "ok": ok, "duration_ms": ms, "packs": packs, "error": error,
                                      "input": input, "counts_quota": counts_quota}).execute()
    except Exception as exc:  # noqa: BLE001 — registro não derruba a resposta
        logger.warning("[mcp] falha ao registrar chamada: %s", type(exc).__name__)


# ---------------------------------------------------------------------------
# Ferramentas
# ---------------------------------------------------------------------------
def list_packs(sb: Any, user_id: str) -> list[dict]:
    from app.services import supabase_repo
    cols = "id,name,date_start,date_stop"
    own = with_postgrest_retry("mcp:list_packs",
                               lambda: sb.table("packs").select(cols).eq("user_id", user_id).execute()).data or []
    shared = supabase_repo.list_shared_packs(user_id)
    out = []
    for p in own + shared:
        # Sem conversion_types: com dezenas de packs a lista passava de 150 KB (os eventos saem em `contexto`).
        item = {k: p.get(k) for k in ("id", "name", "date_start", "date_stop")}
        if p.get("shared_role"):
            item["compartilhado"] = {"papel": p["shared_role"], "dono": p.get("shared_owner_name")}
        out.append(item)
    return sorted(out, key=lambda p: str(p.get("name") or "").lower())


def _events(sb: Any, pack_ids: list[str]) -> list[str]:
    rows = with_postgrest_retry("mcp:events", lambda: sb.table("packs").select("conversion_types").in_("id", pack_ids).execute()).data or []
    return sorted({e for r in rows for e in (r.get("conversion_types") or [])})


_conflicts: dict[tuple[str, tuple[str, ...]], tuple[float, list]] = {}


def _conflicts_cached(sb: Any, user_id: str, ids: list[str]) -> list:
    """detect_pack_conflicts custa 1–2 s; o cliente repete os mesmos packs a cada chamada."""
    key = (user_id, tuple(sorted(ids)))
    hit = _conflicts.get(key)
    if hit and time.monotonic() - hit[0] < CONFLICT_CACHE_S:
        return hit[1]
    pairs = scope_mod.find_pack_conflicts(sb, user_id, ids)
    if len(_conflicts) > 1000:
        _conflicts.clear()
    _conflicts[key] = (time.monotonic(), pairs)
    return pairs


def _pack_ids(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        raise ValueError("`packs` é obrigatório: uma lista de ids de listar_packs.")
    ids: list[str] = []
    for x in raw:
        s = str(x or "").strip()
        if s and s not in ids:
            ids.append(s)
    if not ids:
        raise ValueError("`packs` é obrigatório: uma lista de ids de listar_packs.")
    if len(ids) > config.CHAT_MAX_PACKS:
        raise ValueError(f"No máximo {config.CHAT_MAX_PACKS} packs por chamada.")
    return ids


def _period(args: dict, today: date) -> tuple[date, date]:
    try:
        stop = date.fromisoformat(str(args["fim"])) if args.get("fim") else today
        start = date.fromisoformat(str(args["inicio"])) if args.get("inicio") else stop - timedelta(days=6)
    except ValueError:
        raise ValueError("Datas no formato AAAA-MM-DD.") from None
    if stop < start:
        raise ValueError("Período inválido: fim antes do início.")
    return start, stop


def _text(obj: Any) -> str:
    return obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)


async def call_tool(sb: Any, user_id: str, name: str, args: Any) -> tuple[Any, bool, Optional[dict], bool]:
    """(texto do resultado, ok, tela, falha nossa). O texto e uma lista de blocos MCP (texto +
    imagem) quando a ferramenta devolve imagem (get_images); erro e sempre texto. Erro de uso volta como texto com ok=False: o
    modelo lê e corrige. `tela` é o widget do chat, para o host que desenha MCP Apps
    (structuredContent). "Falha nossa" (sandbox ocupado, erro interno) não conta na cota."""
    args = dict(args) if isinstance(args, dict) else {}
    if name == "listar_packs":
        packs = await asyncio.to_thread(list_packs, sb, user_id)
        return _text({"packs": packs}), True, None, False
    try:
        ids = _pack_ids(args.pop("packs", None))
        today = datetime.now(timezone.utc).date()
        period = _period(args, today) if name == "contexto" else None
    except ValueError as exc:
        return str(exc), False, None, False
    evento = str(args.pop("evento", "") or "").strip() or None

    conflicts = await asyncio.to_thread(_conflicts_cached, sb, user_id, ids)
    if conflicts:
        return ("Estes packs compartilham anúncios no mesmo dia (o gasto seria somado duas vezes). "
                f"Use-os em chamadas separadas. Pares: {conflicts}"), False, None, False
    sc = await asyncio.to_thread(scope_mod.open_scope, sb, user_id, ids, evento, config.CHAT_SCOPE_TTL_S)
    try:
        if sc.is_empty or sc.missing_pack_ids:
            return ("Pack inacessível para este usuário: " + ", ".join(sc.missing_pack_ids or ids)
                     + ". Use os ids de listar_packs."), False, None, False
        if name == "contexto":
            # O perfil (ad_daily, sandbox) roda junto com o resto: o contexto espera o mais lento, nao a soma.
            crit, events, judgment, profile = await asyncio.gather(
                asyncio.to_thread(criteria_mod.resolve_criteria, sb, user_id, sc.action_key is not None,
                                  {p.pack_id: p.name for p in sc.packs}, sc.owners, period),
                asyncio.to_thread(_events, sb, [p.pack_id for p in sc.packs]),
                asyncio.to_thread(judgment_tool.setup_line_for, sb, sc),
                profile_mod.profile_text(sc),
            )
            text = prompt_mod.mcp_context(sc, period[0], period[1], today, criteria=crit, judgment=judgment, profile=profile)
            return text + "\nEventos de conversão disponíveis nestes packs (valores de `evento`): " + (", ".join(events) or "nenhum") + ".", True, None, False
        if name == images_mod.TOOL_NAME:
            content, ok = await images_mod.run(sc, sb, args)
            return content, ok, None, False
        outcome = await chat_tools.execute_tool(name, args, sc, sb)
        tela = None
        if outcome.widget and outcome.ok:
            tela = dict(outcome.widget)
            if tela.get("ver_no_manager"):
                tela["ver_no_manager"] = outcome.payload["ver_no_manager"] = config.FRONTEND_BASE_URL.rstrip("/") + tela["ver_no_manager"]
        infra = not outcome.ok and (outcome.error or "").startswith(_INFRA_ERRORS)
        return outcome.tool_result_content(), outcome.ok, (tela if name in UI_TOOLS else None), infra
    finally:
        await asyncio.to_thread(scope_mod.close_scope, sb, sc.token)


# ---------------------------------------------------------------------------
# JSON-RPC
# ---------------------------------------------------------------------------
async def handle(message: Any, *, sb: Any, user_id: str, token_id: Optional[str]) -> Optional[dict]:
    """Uma mensagem JSON-RPC -> resposta (None para notificação)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _err(None, -32600, "Invalid Request")
    mid = message.get("id")
    if "id" not in message:          # notificação (ex.: notifications/initialized): sem resposta
        return None
    method, params = message["method"], message.get("params") or {}
    try:
        if method == "initialize":
            asked = str(params.get("protocolVersion") or "")
            return _ok(mid, {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}, "resources": {}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            })
        if method == "ping":
            return _ok(mid, {})
        if method == "tools/list":
            return _ok(mid, {"tools": tool_list()})
        if method == "tools/call":
            return _ok(mid, await _tools_call(params, sb=sb, user_id=user_id, token_id=token_id))
        if method == "resources/list":
            return _ok(mid, {"resources": ui_resources()})
        if method == "resources/templates/list":
            return _ok(mid, {"resourceTemplates": []})
        if method == "resources/read":
            return _ok(mid, read_ui_resource(str(params.get("uri") or "")))
        raise McpError(-32601, f"Method not found: {method}")
    except McpError as exc:
        return _err(mid, exc.code, str(exc))
    except Exception as exc:  # noqa: BLE001 — banco lento/fora (cota, escopo): erro legível, não 500 sem corpo
        logger.exception("[mcp] %s falhou", method)
        return _err(mid, -32603, f"Falha temporária no Hookify ({type(exc).__name__}). Tente de novo em alguns segundos.")


async def _tools_call(params: dict, *, sb: Any, user_id: str, token_id: Optional[str]) -> dict:
    name = str(params.get("name") or "")
    if name not in TOOL_NAMES:
        raise McpError(-32602, f"Ferramenta desconhecida: {name}")
    used = await asyncio.to_thread(calls_today, sb, user_id)
    if used >= DAILY_CALL_QUOTA:
        return {"content": [{"type": "text", "text": f"Limite de {DAILY_CALL_QUOTA} chamadas por dia ao Hookify atingido. Volta à meia-noite (horário de Brasília)."}],
                "isError": True}
    t0 = time.perf_counter()
    try:
        text, ok, tela, infra = await call_tool(sb, user_id, name, params.get("arguments"))
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("[mcp] %s falhou", name)
        text, ok, tela, infra = f"Falha interna no Hookify ({type(exc).__name__}). Tente de novo.", False, None, True
    args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    packs = args.get("packs")
    asked = {k: v for k, v in args.items() if k != "packs"}
    await asyncio.to_thread(log_call, sb, user_id, token_id, name, ok, int((time.perf_counter() - t0) * 1000),
                            len(packs) if isinstance(packs, list) else None, None if ok else text[:300],
                            _text(asked)[:INPUT_LOG_CHARS] if asked else None, not infra)
    out = {"content": text if isinstance(text, list) else [{"type": "text", "text": text}], "isError": not ok}
    if tela is not None:
        out["structuredContent"] = tela
    return out


def _ok(mid: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}
