"""Cliente de LLM do Chat Analista — a unica porta do backend para a Anthropic.

Interface fina de proposito (dec. 10): o loop do agente fala com `LLMClient`
e recebe `LLMReply` (blocos de texto, pedidos de ferramenta, motivo de parada,
uso). A SDK so e importada dentro de `AnthropicLLMClient`, para a suite rodar
sem rede e sem a dependencia; nos testes o loop recebe um cliente falso.

O que este modulo NAO decide: prompt (prompt.py), ferramentas (tools.py),
tetos (agent_loop.py). Ele so traduz ida e volta e coloca o `cache_control`
onde o design manda (6.4): o prefixo estatico ja vem marcado de prompt.py; o
ultimo `tool_result` de cada volta e marcado pelo loop.
"""
from __future__ import annotations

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
        pi = config.CHAT_PRICE_INPUT_USD_PER_MTOK / 1_000_000
        po = config.CHAT_PRICE_OUTPUT_USD_PER_MTOK / 1_000_000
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
