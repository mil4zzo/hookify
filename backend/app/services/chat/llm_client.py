"""Cliente de LLM do Chat Analista — a unica porta do backend para a Anthropic.

Interface fina de proposito (dec. 10): o loop do agente fala com `LLMClient`
e recebe `LLMReply` (blocos de texto, pedidos de ferramenta, motivo de parada,
uso). As SDKs so sao importadas dentro de cada cliente, para a suite rodar sem
rede e sem as dependencias; nos testes o loop recebe um cliente falso.

Tres clientes implementam a interface (`CHAT_PROVIDER`):
  * `AnthropicLLMClient` ('anthropic') — o desenhado, com os dois breakpoints de cache.
  * `OpenAIResponsesLLMClient` ('openai') — Responses API: ferramentas COM raciocinio.
    O raciocinio de uma volta vai para a seguinte CRIPTOGRAFADO (store=False +
    include=reasoning.encrypted_content): nada fica guardado na OpenAI e o modelo
    nao perde o fio entre uma consulta e outra.
  * `OpenAILLMClient` ('openai-chat') — Chat Completions. A familia gpt-5.6 recusa
    ferramentas+raciocinio ali; serve para modelo sem raciocinio.
Os dois da OpenAI traduzem o formato Anthropic (que o loop fala) e de volta. Existem
porque a verificacao de identidade da organizacao bloqueou a API da Anthropic; o
resto do sistema nao muda uma linha. O cache da OpenAI e automatico, entao
`cache_control` e ignorado la.

O que este modulo NAO decide: prompt (prompt.py), ferramentas (tools.py),
tetos (agent_loop.py). Ele so traduz ida e volta e coloca o `cache_control`
onde o design manda (6.4): o prefixo estatico ja vem marcado de prompt.py; o
ultimo `tool_result` de cada volta e marcado pelo loop.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from app.core import config

logger = logging.getLogger(__name__)


@dataclass
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    # Modelo que respondeu: decide o preco (catalogo em config). None = preco global.
    model: Optional[str] = None

    @property
    def input_total(self) -> int:
        """Tudo que entrou no contexto desta chamada (o que conta no orcamento)."""
        return self.input_tokens + self.cache_creation_input_tokens + self.cache_read_input_tokens

    def add(self, other: "LLMUsage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_creation_input_tokens += other.cache_creation_input_tokens
        self.cache_read_input_tokens += other.cache_read_input_tokens

    def cost_usd(self) -> float:
        prices = config.CHAT_MODEL_CATALOG.get(self.model or "")
        pi = (prices["input"] if prices else config.CHAT_PRICE_INPUT_USD_PER_MTOK) / 1_000_000
        po = (prices["output"] if prices else config.CHAT_PRICE_OUTPUT_USD_PER_MTOK) / 1_000_000
        return round(
            self.input_tokens * pi
            + self.cache_creation_input_tokens * pi * config.CHAT_PRICE_CACHE_WRITE_MULT
            + self.cache_read_input_tokens * pi * config.CHAT_PRICE_CACHE_READ_MULT
            + self.output_tokens * po,
            6,
        )

    def as_dict(self) -> dict:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_creation_input_tokens": self.cache_creation_input_tokens,
            "cache_read_input_tokens": self.cache_read_input_tokens,
            "cost_usd": self.cost_usd(),
        }


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict


@dataclass
class LLMReply:
    stop_reason: str                      # 'end_turn' | 'tool_use' | 'max_tokens' | ...
    text_blocks: list[str] = field(default_factory=list)
    tool_uses: list[ToolUse] = field(default_factory=list)
    usage: LLMUsage = field(default_factory=LLMUsage)
    content: list[dict] = field(default_factory=list)   # blocos crus, reenviados como turno do assistente

    @property
    def text(self) -> str:
        return "\n\n".join(t for t in self.text_blocks if t and t.strip()).strip()


class LLMError(RuntimeError):
    """Falha da API (rede, 5xx, 429 apos os retries da SDK). O loop grava `failed`."""


class LLMClient(Protocol):
    async def complete(
        self,
        *,
        system: list[dict],
        tools: list[dict],
        messages: list[dict],
        max_tokens: int,
        tool_choice: Optional[dict] = None,
    ) -> LLMReply: ...


class AnthropicLLMClient:
    """Implementacao real. `api_key` None => a SDK le ANTHROPIC_API_KEY."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None, timeout_s: Optional[float] = None):
        from anthropic import AsyncAnthropic  # import tardio: dependencia so do chat

        self.model = model or config.CHAT_MODEL
        # max_retries=2 da SDK cobre 429/529/rede; o timeout por chamada fica
        # abaixo do teto do loop para o wait_for nao ser quem cancela a SDK.
        self._client = AsyncAnthropic(
            api_key=api_key or config.CHAT_ANTHROPIC_API_KEY,
            max_retries=2,
            timeout=timeout_s or max(30.0, config.CHAT_MAX_SECONDS - 20),
        )

    async def complete(
        self,
        *,
        system: list[dict],
        tools: list[dict],
        messages: list[dict],
        max_tokens: int,
        tool_choice: Optional[dict] = None,
    ) -> LLMReply:
        import anthropic

        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": int(max_tokens),
            "system": system,
            "tools": tools,
            "messages": messages,
        }
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
        try:
            msg = await self._client.messages.create(**kwargs)
        except anthropic.APIError as exc:  # inclui status e conexao
            status = getattr(exc, "status_code", None)
            logger.warning("[chat] Anthropic API falhou status=%s: %s", status, exc)
            raise LLMError(f"API da Anthropic falhou ({status or type(exc).__name__})") from exc
        return parse_message(msg)


def parse_message(msg: Any) -> LLMReply:
    """Objeto Message da SDK (ou dict com o mesmo formato) -> LLMReply."""
    get = (lambda o, k, d=None: o.get(k, d)) if isinstance(msg, dict) else (lambda o, k, d=None: getattr(o, k, d))
    usage_obj = get(msg, "usage")
    usage = LLMUsage()
    if usage_obj is not None:
        ug = (lambda k: usage_obj.get(k)) if isinstance(usage_obj, dict) else (lambda k: getattr(usage_obj, k, None))
        usage = LLMUsage(
            input_tokens=int(ug("input_tokens") or 0),
            output_tokens=int(ug("output_tokens") or 0),
            cache_creation_input_tokens=int(ug("cache_creation_input_tokens") or 0),
            cache_read_input_tokens=int(ug("cache_read_input_tokens") or 0),
        )
    texts: list[str] = []
    uses: list[ToolUse] = []
    raw: list[dict] = []
    for block in get(msg, "content", []) or []:
        bg = (lambda k: block.get(k)) if isinstance(block, dict) else (lambda k: getattr(block, k, None))
        btype = bg("type")
        if btype == "text":
            t = str(bg("text") or "")
            texts.append(t)
            raw.append({"type": "text", "text": t})
        elif btype == "tool_use":
            inp = bg("input")
            inp = dict(inp) if isinstance(inp, dict) else {}
            uses.append(ToolUse(id=str(bg("id")), name=str(bg("name")), input=inp))
            raw.append({"type": "tool_use", "id": str(bg("id")), "name": str(bg("name")), "input": inp})
        # outros tipos (thinking etc.) nao sao pedidos e nao entram
    return LLMReply(
        stop_reason=str(get(msg, "stop_reason") or ""),
        text_blocks=texts,
        tool_uses=uses,
        usage=usage,
        content=raw,
    )


# ---------------------------------------------------------------------------
# OpenAI: traducao do formato que o loop fala
# ---------------------------------------------------------------------------
def _system_text(system: list[dict]) -> str:
    """Os blocos do system viram um texto so (o Chat Completions nao tem blocos)."""
    return "\n\n".join(str(b.get("text") or "") for b in (system or []) if isinstance(b, dict)).strip()


def _tools_openai(tools: list[dict]) -> list[dict]:
    return [
        {"type": "function", "function": {
            "name": t["name"], "description": t.get("description", ""),
            "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
        }}
        for t in (tools or [])
    ]


def _messages_openai(messages: list[dict]) -> list[dict]:
    """Blocos Anthropic -> mensagens do Chat Completions.

    Um turno do usuario com `tool_result` vira N mensagens `role="tool"` (uma por
    resultado, na ordem); o texto que o loop acrescenta depois deles (a instrucao
    da volta final) vira uma mensagem `role="user"` DEPOIS delas — a ordem importa,
    a API recusa um tool_result que nao siga o tool_call correspondente.
    """
    out: list[dict] = []
    for m in messages or []:
        role = m.get("role")
        blocks = m.get("content") or []
        if isinstance(blocks, str):
            out.append({"role": role, "content": blocks})
            continue
        texts: list[str] = []
        calls: list[dict] = []
        for b in blocks:
            if not isinstance(b, dict):
                continue
            btype = b.get("type")
            if btype == "text":
                texts.append(str(b.get("text") or ""))
            elif btype == "tool_use":
                calls.append({"id": str(b.get("id")), "type": "function", "function": {
                    "name": str(b.get("name")), "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}})
            elif btype == "tool_result":
                out.append({"role": "tool", "tool_call_id": str(b.get("tool_use_id")),
                            "content": str(b.get("content") or "")})
        if role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": "\n\n".join(t for t in texts if t) or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        elif texts:
            out.append({"role": "user", "content": "\n\n".join(t for t in texts if t)})
    return out


def parse_openai_completion(msg: Any) -> LLMReply:
    """Resposta do Chat Completions (objeto da SDK ou dict) -> LLMReply."""
    get = (lambda o, k, d=None: o.get(k, d)) if isinstance(msg, dict) else (lambda o, k, d=None: getattr(o, k, d))
    usage_obj = get(msg, "usage")
    usage = LLMUsage()
    if usage_obj is not None:
        ug = (lambda k: usage_obj.get(k)) if isinstance(usage_obj, dict) else (lambda k: getattr(usage_obj, k, None))
        details = ug("prompt_tokens_details")
        cached = 0
        if details is not None:
            dg = (lambda k: details.get(k)) if isinstance(details, dict) else (lambda k: getattr(details, k, None))
            cached = int(dg("cached_tokens") or 0)
        # Como na Anthropic: `input_tokens` e o que NAO veio do cache.
        usage = LLMUsage(
            input_tokens=max(0, int(ug("prompt_tokens") or 0) - cached),
            output_tokens=int(ug("completion_tokens") or 0),
            cache_read_input_tokens=cached,
        )
    choices = get(msg, "choices") or []
    if not choices:
        return LLMReply("end_turn", [], [], usage, [])
    ch = choices[0]
    cg = (lambda k, d=None: ch.get(k, d)) if isinstance(ch, dict) else (lambda k, d=None: getattr(ch, k, d))
    message = cg("message") or {}
    mg = (lambda k: message.get(k)) if isinstance(message, dict) else (lambda k: getattr(message, k, None))
    text = str(mg("content") or "")
    raw_calls = mg("tool_calls") or []
    uses: list[ToolUse] = []
    content: list[dict] = []
    if text:
        content.append({"type": "text", "text": text})
    for c in raw_calls:
        cgc = (lambda k: c.get(k)) if isinstance(c, dict) else (lambda k: getattr(c, k, None))
        fn = cgc("function")
        fg = (lambda k: fn.get(k)) if isinstance(fn, dict) else (lambda k: getattr(fn, k, None))
        try:
            args = json.loads(fg("arguments") or "{}")
        except (json.JSONDecodeError, TypeError):
            args = {}
        if not isinstance(args, dict):
            args = {}
        cid, name = str(cgc("id")), str(fg("name"))
        uses.append(ToolUse(cid, name, args))
        content.append({"type": "tool_use", "id": cid, "name": name, "input": args})
    finish = str(cg("finish_reason") or "")
    stop = {"tool_calls": "tool_use", "length": "max_tokens", "stop": "end_turn"}.get(finish, finish or "end_turn")
    return LLMReply(stop, [text] if text else [], uses, usage, content)


class OpenAILLMClient:
    """Mesma interface, provedor OpenAI. `api_key` None => le OPENAI_API_KEY."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None, timeout_s: Optional[float] = None):
        from openai import AsyncOpenAI  # import tardio: dependencia so do chat

        self.model = model or config.CHAT_OPENAI_MODEL
        # Ligado quando a API recusa ferramentas+raciocinio: as chamadas seguintes
        # deste processo ja saem com 'none' e nao gastam uma ida e volta a toa.
        self._force_no_reasoning = False
        self._client = AsyncOpenAI(
            api_key=api_key or config.CHAT_OPENAI_API_KEY,
            max_retries=2,
            timeout=timeout_s or max(30.0, config.CHAT_MAX_SECONDS - 20),
        )

    async def complete(
        self,
        *,
        system: list[dict],
        tools: list[dict],
        messages: list[dict],
        max_tokens: int,
        tool_choice: Optional[dict] = None,
    ) -> LLMReply:
        import openai

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": ([{"role": "system", "content": _system_text(system)}] if system else []) + _messages_openai(messages),
            "max_completion_tokens": int(max_tokens),
        }
        if tools:
            payload["tools"] = _tools_openai(tools)
            # {"type": "none"} da Anthropic = "none" no Chat Completions.
            payload["tool_choice"] = "none" if (tool_choice or {}).get("type") == "none" else "auto"
        if self._force_no_reasoning and payload.get("tools"):
            payload["reasoning_effort"] = "none"
        elif config.CHAT_OPENAI_REASONING_EFFORT:
            payload["reasoning_effort"] = config.CHAT_OPENAI_REASONING_EFFORT
        try:
            res = await self._client.chat.completions.create(**payload)
        except openai.APIStatusError as exc:
            # Duas incompatibilidades conhecidas, cada uma com UMA retentativa —
            # ambas descobertas pela propria mensagem da API, nao por lista de modelos:
            #   1. modelo antigo so aceita `max_tokens`;
            #   2. modelo de raciocinio (familia gpt-5.6) NAO aceita ferramentas junto
            #      com raciocinio neste endpoint: "use /v1/responses or set
            #      reasoning_effort to 'none'". Como o loop SEMPRE manda ferramentas,
            #      cair para 'none' e o que mantem o chat funcionando aqui.
            text = str(exc)
            retry = None
            if exc.status_code == 400 and "max_completion_tokens" in text:
                payload["max_tokens"] = payload.pop("max_completion_tokens")
                retry = "max_tokens"
            elif exc.status_code == 400 and "reasoning_effort" in text and payload.get("tools"):
                payload["reasoning_effort"] = "none"
                self._force_no_reasoning = True
                retry = "reasoning_effort=none"
            if retry is None:
                logger.warning("[chat] OpenAI falhou status=%s: %s", exc.status_code, exc)
                raise LLMError(f"API da OpenAI falhou ({exc.status_code})") from exc
            logger.info("[chat] OpenAI recusou o pedido; repetindo com %s", retry)
            try:
                res = await self._client.chat.completions.create(**payload)
            except openai.APIError as exc2:
                raise LLMError(f"API da OpenAI falhou ({getattr(exc2, 'status_code', type(exc2).__name__)})") from exc2
        except openai.APIError as exc:
            logger.warning("[chat] OpenAI falhou: %s", exc)
            raise LLMError(f"API da OpenAI falhou ({type(exc).__name__})") from exc
        return parse_openai_completion(res)


# ---------------------------------------------------------------------------
# OpenAI Responses API: ferramentas COM raciocinio
# ---------------------------------------------------------------------------
# Bloco opaco no turno do assistente: os itens de saida CRUS da volta (raciocinio
# criptografado, texto, chamadas de ferramenta), reenviados na volta seguinte
# exatamente como vieram. Nunca vai para o banco (so o texto e gravado) nem para
# outro provedor (o provedor e fixo durante uma mensagem).
OPENAI_ITEMS = "openai_items"


def _tools_responses(tools: list[dict]) -> list[dict]:
    """No Responses API a funcao e plana (sem o envelope "function" do Chat Completions)."""
    return [
        {"type": "function", "name": t["name"], "description": t.get("description", ""),
         "parameters": t.get("input_schema") or {"type": "object", "properties": {}}}
        for t in (tools or [])
    ]


def _input_responses(messages: list[dict]) -> list[dict]:
    """Formato Anthropic do loop -> itens de entrada do Responses API.

    - Turno do assistente com o bloco `openai_items`: os itens crus, na ordem em que
      vieram (o raciocinio PRECISA preceder a chamada de ferramenta que gerou).
    - Turno do assistente sem ele (historico, so texto): mensagem de texto.
    - Turno do usuario: cada `tool_result` vira `function_call_output` (ligado pelo
      call_id) e o texto que o loop acrescenta depois vira mensagem do usuario DEPOIS.
    """
    out: list[dict] = []
    for m in messages or []:
        role = m.get("role")
        blocks = m.get("content") or []
        if isinstance(blocks, str):
            out.append({"role": role, "content": blocks})
            continue
        if role == "assistant":
            raw = next((b for b in blocks if isinstance(b, dict) and b.get("type") == OPENAI_ITEMS), None)
            if raw is not None:
                out.extend(raw.get("items") or [])
                continue
            for b in blocks:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and b.get("text"):
                    out.append({"role": "assistant", "content": str(b["text"])})
                elif b.get("type") == "tool_use":
                    out.append({"type": "function_call", "call_id": str(b.get("id")), "name": str(b.get("name")),
                                "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)})
            continue
        texts: list[str] = []
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_result":
                out.append({"type": "function_call_output", "call_id": str(b.get("tool_use_id")),
                            "output": str(b.get("content") or "")})
            elif b.get("type") == "text":
                texts.append(str(b.get("text") or ""))
        if any(texts):
            out.append({"role": "user", "content": "\n\n".join(t for t in texts if t)})
    return out


def _as_dict(item: Any) -> dict:
    if isinstance(item, dict):
        return item
    dump = getattr(item, "model_dump", None)
    return dump(exclude_none=True) if callable(dump) else {}


def parse_responses(resp: Any) -> LLMReply:
    """Resposta do Responses API (objeto da SDK ou dict) -> LLMReply."""
    def g(o: Any, k: str, d: Any = None) -> Any:
        return o.get(k, d) if isinstance(o, dict) else getattr(o, k, d)

    usage = LLMUsage()
    u = g(resp, "usage")
    if u is not None:
        details = g(u, "input_tokens_details")
        cached = int(g(details, "cached_tokens") or 0) if details is not None else 0
        # como na Anthropic: `input_tokens` e o que NAO veio do cache. Raciocinio ja
        # esta dentro de output_tokens (e e cobrado como saida).
        usage = LLMUsage(
            input_tokens=max(0, int(g(u, "input_tokens") or 0) - cached),
            output_tokens=int(g(u, "output_tokens") or 0),
            cache_read_input_tokens=cached,
        )
    texts: list[str] = []
    uses: list[ToolUse] = []
    raw_items: list[dict] = []
    for item in g(resp, "output") or []:
        d = _as_dict(item)
        if not d:
            continue
        raw_items.append(d)
        kind = d.get("type")
        if kind == "message":
            for c in d.get("content") or []:
                if isinstance(c, dict) and c.get("type") == "output_text" and c.get("text"):
                    texts.append(str(c["text"]))
        elif kind == "function_call":
            try:
                args = json.loads(d.get("arguments") or "{}")
            except (json.JSONDecodeError, TypeError):
                args = {}
            uses.append(ToolUse(str(d.get("call_id")), str(d.get("name")), args if isinstance(args, dict) else {}))
    content: list[dict] = [{"type": "text", "text": t} for t in texts]
    content += [{"type": "tool_use", "id": x.id, "name": x.name, "input": x.input} for x in uses]
    content.append({"type": OPENAI_ITEMS, "items": raw_items})
    incomplete = g(resp, "incomplete_details")
    reason = g(incomplete, "reason") if incomplete is not None else None
    if uses:
        stop = "tool_use"
    elif g(resp, "status") == "incomplete" and reason == "max_output_tokens":
        stop = "max_tokens"
    else:
        stop = "end_turn"
    return LLMReply(stop, texts, uses, usage, content)


class OpenAIResponsesLLMClient:
    """Responses API da OpenAI: ferramentas e raciocinio na mesma chamada."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None, timeout_s: Optional[float] = None):
        from openai import AsyncOpenAI  # import tardio: dependencia so do chat

        self.model = model or config.CHAT_OPENAI_MODEL
        self._client = AsyncOpenAI(
            api_key=api_key or config.CHAT_OPENAI_API_KEY,
            max_retries=2,
            timeout=timeout_s or max(30.0, config.CHAT_MAX_SECONDS - 20),
        )

    async def complete(
        self,
        *,
        system: list[dict],
        tools: list[dict],
        messages: list[dict],
        max_tokens: int,
        tool_choice: Optional[dict] = None,
    ) -> LLMReply:
        import openai

        payload: dict[str, Any] = {
            "model": self.model,
            "input": _input_responses(messages),
            # o raciocinio conta dentro do teto de saida: o teto do loop (a RESPOSTA)
            # sozinho deixaria o modelo sem espaco para pensar
            "max_output_tokens": max(int(max_tokens), config.CHAT_OPENAI_MAX_OUTPUT_TOKENS),
            # nada guardado na OpenAI; o raciocinio viaja criptografado com a conversa
            "store": False,
            "include": ["reasoning.encrypted_content"],
        }
        instructions = _system_text(system)
        if instructions:
            payload["instructions"] = instructions
        if tools:
            payload["tools"] = _tools_responses(tools)
            payload["tool_choice"] = "none" if (tool_choice or {}).get("type") == "none" else "auto"
        if config.CHAT_OPENAI_REASONING_EFFORT:
            payload["reasoning"] = {"effort": config.CHAT_OPENAI_REASONING_EFFORT}
        try:
            resp = await self._client.responses.create(**payload)
        except openai.APIStatusError as exc:
            logger.warning("[chat] OpenAI (responses) falhou status=%s: %s", exc.status_code, exc)
            raise LLMError(f"API da OpenAI falhou ({exc.status_code})") from exc
        except openai.APIError as exc:
            logger.warning("[chat] OpenAI (responses) falhou: %s", exc)
            raise LLMError(f"API da OpenAI falhou ({type(exc).__name__})") from exc
        return parse_responses(resp)


def active_model_name() -> str:
    """O modelo que vai responder, conforme `CHAT_PROVIDER` (gravado no `usage`)."""
    return config.CHAT_OPENAI_MODEL if config.CHAT_PROVIDER.startswith("openai") else config.CHAT_MODEL


def build_llm_client(model: Optional[str] = None) -> LLMClient:
    """O cliente do modelo escolhido na tela (catalogo em config) ou, sem escolha, do
    provedor configurado (`CHAT_PROVIDER`). `openai-chat` continua valendo para modelo
    OpenAI sem raciocinio."""
    entry = config.CHAT_MODEL_CATALOG.get(model or "")
    if entry:
        if entry["provider"] == "anthropic":
            return AnthropicLLMClient(model=model)
        if config.CHAT_PROVIDER == "openai-chat":
            return OpenAILLMClient(model=model)
        return OpenAIResponsesLLMClient(model=model)
    provider = config.CHAT_PROVIDER
    if provider == "openai":
        return OpenAIResponsesLLMClient()
    if provider == "openai-chat":
        return OpenAILLMClient()
    if provider not in ("anthropic", ""):
        raise LLMError(f"CHAT_PROVIDER desconhecido: {provider!r} (use 'anthropic', 'openai' ou 'openai-chat')")
    return AnthropicLLMClient()

