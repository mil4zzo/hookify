"""O loop do agente do Chat Analista (design 6.4) — uma mensagem, do claim ao
resultado gravado.

Tetos (todos de env, config CHAT_*): 15 voltas (na ultima o modelo e obrigado a
responder com o que tem -> `partial`), 3 min no total (-> `failed`), 3 falhas
seguidas na mesma ferramenta (-> volta final forcada, `partial`), orcamento de
entrada acumulada por mensagem (estourou: `partial` se ja ha texto, `failed` se
nao), `max_tokens` da resposta (cortou: `partial`). Cancelamento cooperativo:
`cancel_requested_at` lido entre voltas -> `cancelled`; a task cancelada por fora
(deploy) tambem grava `cancelled`.

O que vai para a API: o prefixo estatico (ferramentas + regras + dicionario) com
o breakpoint de cache de prompt.py, o setup da conversa, o historico SO como
texto (respostas + as consultas usadas, sem resultado bruto, ate
CHAT_HISTORY_MAX_CHARS) e a pergunta. Dentro da mensagem, os blocos tool_use /
tool_result de cada volta ficam, e o ULTIMO tool_result leva o segundo
breakpoint de cache (movido a cada volta).

Cleanup blindado (`_run_shielded`: asyncio.shield + re-espera): a linha da
mensagem sempre sai de `pending`, o lease do usuario e solto e o escopo
(chat.query_scopes) e apagado — mesmo com CancelledError no meio de uma consulta
e mesmo que cheguem MAIS cancel() durante o proprio cleanup (shutdown insistindo).
O design dizia `anyio.CancelScope(shield=True)`; medido: o shield do anyio nao
segura um task.cancel() nativo do asyncio — o 2o cancel mata o cleanup no meio.

Este modulo nao conhece rota nem HTTP; recebe um `MessageJob` e devolve o status
final. Toda ida ao PostgREST e por `asyncio.to_thread` (caminho 100% async).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Optional

from app.core import config
from app.services.chat import brakes, criteria as criteria_mod, judgment_tool, scope as scope_mod, tools, widgets
from app.services.chat.llm_client import (
    LLMClient,
    LLMError,
    LLMReply,
    LLMUsage,
    active_model_name,
    build_llm_client,
)
from app.services.chat.prompt import build_system
from app.services.chat.store import ChatStore, now_iso

logger = logging.getLogger(__name__)

FINAL_NUDGE_TURNS = (
    "Limite de consultas desta pergunta atingido. Responda AGORA com o que ja apurou, "
    "sem novas consultas, e diga em uma linha o que ficou sem verificar."
)
FINAL_NUDGE_FAILURES = (
    "As consultas falharam 3 vezes seguidas. Nao tente de novo: explique em poucas linhas "
    "o que tentou e por que nao deu, e responda com o que ja tem."
)
TOOL_CHOICE_NONE = {"type": "none"}


@dataclass
class MessageJob:
    user_id: str
    conversation_id: str
    message_id: str                 # linha `pending` do assistente (ja criada no claim)
    user_text: str
    pack_ids: list[str]
    action_type: Optional[str]
    focus_start: date
    focus_stop: date
    needs_title: bool = False
    action_type_label: Optional[str] = None
    # Modelo escolhido na tela para ESTA pergunta (ja validado na rota). None = padrao.
    model: Optional[str] = None


@dataclass
class RunState:
    status: str = "failed"
    failure_reason: Optional[str] = None
    content: str = ""
    progress: list[dict] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    usage: LLMUsage = field(default_factory=LLMUsage)
    calls: int = 0
    turns: int = 0
    scope_token: Optional[str] = None
    started: float = field(default_factory=time.perf_counter)

    def usage_dict(self) -> dict:
        d = self.usage.as_dict()
        d.update({"model": self.usage.model or active_model_name(), "calls": self.calls, "turns": self.turns,
                  "duration_ms": int((time.perf_counter() - self.started) * 1000)})
        return d


# ---------------------------------------------------------------------------
# Historico: so texto
# ---------------------------------------------------------------------------
_SQL_MAX = 600


def history_messages(rows: list[dict], max_chars: int) -> list[dict]:
    """Linhas de chat_messages -> turnos user/assistant so de texto.

    Entram: user; assistant complete/partial; system (como nota no turno do
    usuario). Ficam de fora: pending/failed/cancelled (nao foram resposta).
    Assistant leva as consultas usadas (SQL curto), nunca o resultado bruto.
    Turnos consecutivos do mesmo papel sao fundidos; o mais antigo cai primeiro
    ate caber em max_chars; o primeiro turno e sempre do usuario.
    """
    turns: list[tuple[str, str]] = []
    for r in rows:
        role = str(r.get("role") or "")
        text = str(r.get("content") or "").strip()
        status = str(r.get("status") or "complete")
        if role == "user":
            if text:
                turns.append(("user", text))
        elif role == "system":
            if text:
                turns.append(("user", f"(Nota do sistema: {text})"))
        elif role == "assistant":
            if status not in ("complete", "partial") or not text:
                continue
            sqls = [
                str(tc.get("input", {}).get("sql") or "")[:_SQL_MAX]
                for tc in (r.get("tool_calls") or [])
                if isinstance(tc, dict) and tc.get("tool") == "run_query" and isinstance(tc.get("input"), dict)
            ]
            sqls = [s for s in sqls if s][:3]
            # `{{lista-1}}` vira a tabela que a pessoa viu: sem isso a pergunta seguinte
            # ("e o segundo da lista?") nao teria a lista.
            for tc in r.get("tool_calls") or []:
                w = tc.get("widget") if isinstance(tc, dict) else None
                if isinstance(w, dict) and w.get("id"):
                    text = text.replace("{{" + str(w["id"]) + "}}", widgets.as_text(w))
            if sqls:
                text += "\n\n[Consultas usadas nesta resposta]\n" + "\n".join(f"```sql\n{s}\n```" for s in sqls)
            turns.append(("assistant", text))
    merged: list[list[str]] = []
    for role, text in turns:
        if merged and merged[-1][0] == role:
            merged[-1][1] += "\n\n" + text
        else:
            merged.append([role, text])
    # corta do inicio ate caber
    total = sum(len(t) for _, t in merged)
    while merged and total > max_chars:
        total -= len(merged[0][1])
        merged.pop(0)
    while merged and merged[0][0] != "user":
        merged.pop(0)
    return [{"role": role, "content": [{"type": "text", "text": text}]} for role, text in merged]


def rows_before_current(rows: list[dict], message_id: str, user_text: str) -> list[dict]:
    """Historico ANTERIOR a esta mensagem: corta na linha `pending` do assistente e
    tira a pergunta atual (ja gravada como ultima linha do usuario) — ela entra
    uma vez, no fim, pelo loop."""
    out: list[dict] = []
    for r in rows:
        if str(r.get("id")) == str(message_id):
            break
        out.append(r)
    if out and out[-1].get("role") == "user" and str(out[-1].get("content") or "").strip() == (user_text or "").strip():
        out.pop()
    return out


def _mark_last_tool_result(messages: list[dict]) -> None:
    """Um unico breakpoint de cache dinamico: no ultimo tool_result da conversa."""
    for m in messages:
        for b in m.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                b.pop("cache_control", None)
    for m in reversed(messages):
        blocks = [b for b in (m.get("content") or []) if isinstance(b, dict) and b.get("type") == "tool_result"]
        if blocks:
            blocks[-1]["cache_control"] = {"type": "ephemeral"}
            return


TITLE_MAX_CHARS = 60


def _cut_title(text: str) -> str:
    """Corta no ultimo espaco antes do teto, com reticencias — nunca no meio da palavra
    ("...do pack EI.31 - Pre-Matr", visto em 22/09). Palavra unica maior que o teto
    (sem espaco na segunda metade) ainda corta seco: nao ha fronteira melhor."""
    t = text.strip()
    if len(t) <= TITLE_MAX_CHARS:
        return t
    head = t[: TITLE_MAX_CHARS - 1]
    space = head.rfind(" ")
    if space >= TITLE_MAX_CHARS // 2:
        head = head[:space]
    return head.rstrip(" ,;:-–—") + "…"


def extract_title(answer: str, question: str) -> str:
    for line in (answer or "").splitlines():
        t = re.sub(r"[`*_#>|]+", "", line).strip(" -:\t")
        if len(t) >= 8 and not t.startswith("|"):
            return _cut_title(t)
    q = re.sub(r"\s+", " ", question or "").strip()
    return _cut_title(q) or "Conversa"


# --- titulo escrito por um modelo barato -----------------------------------
# A primeira linha da resposta costuma ser uma frase de abertura ("No período
# disponível 17–21/09/2026 do pack EI.31 - Pré-Matrícula, os 3 maiores Hooks
# foram:"), que vira um titulo ruim na lista. Um modelo barato escreve um de
# verdade. Roda UMA vez por conversa, DEPOIS de a resposta estar gravada — se
# falhar ou demorar, fica o titulo tirado da resposta e ninguem espera por ele.
TITLE_SYSTEM = (
    "Voce escreve o titulo de uma conversa sobre analise de anuncios, em portugues do "
    "Brasil. Responda APENAS com o titulo, nada mais.\n"
    "- O titulo espelha a PERGUNTA: o que a pessoa quis saber. A resposta serve so para "
    "desambiguar (de qual pack, de qual periodo) — nunca vira o titulo.\n"
    "- Ate 6 palavras e 60 caracteres, em maiuscula so no inicio e em nomes proprios.\n"
    "- Nada de numero da resposta, aspas, markdown, ponto final, 'Analise de' ou "
    "'Conversa sobre'.\n"
    "Exemplos (pergunta -> titulo):\n"
    "qual o top 3 hooks do pack? -> Top 3 hooks do pack\n"
    "qual pack voce esta vendo aqui? -> Qual pack esta em analise\n"
    "quais anuncios devo pausar e por que? -> Anuncios a pausar\n"
    "me explica o que e hold rate -> O que e hold rate\n"
    "o CPR subiu essa semana, o que aconteceu? -> Alta do CPR na semana"
)
TITLE_MAX_TOKENS = 64
TITLE_ANSWER_CHARS = 600   # so o comeco da resposta: o assunto ja esta ali


def build_title_client() -> Optional[LLMClient]:
    """Cliente do modelo de titulo, ou None quando desligado (titulo sai da resposta)."""
    if not config.CHAT_TITLE_MODEL:
        return None
    return build_llm_client(config.CHAT_TITLE_MODEL)


def clean_title(raw: str) -> str:
    """Primeira linha util da resposta do modelo, sem aspas/markdown/ponto final."""
    for line in (raw or "").splitlines():
        t = re.sub(r"[`*_#>]+", "", line).strip().strip('"“”\'')
        t = re.sub(r"\s+", " ", t).strip(" .:-–—")
        if t:
            return _cut_title(t)
    return ""


async def title_for(question: str, answer: str) -> tuple[str, Optional[LLMUsage]]:
    """(titulo, uso da chamada). NUNCA levanta: o titulo do modelo e um luxo, o
    tirado da resposta e o piso."""
    fallback = extract_title(answer, question)
    try:
        client = build_title_client()
    except Exception:  # noqa: BLE001 — SDK ausente, chave faltando, nome invalido
        logger.exception("[chat] cliente do titulo nao subiu; fica o titulo da resposta")
        return fallback, None
    if client is None:
        return fallback, None
    prompt = f"Pergunta:\n{question.strip()}\n\nResposta (comeco):\n{(answer or '').strip()[:TITLE_ANSWER_CHARS]}"
    try:
        reply = await asyncio.wait_for(
            client.complete(
                system=[{"type": "text", "text": TITLE_SYSTEM}],
                tools=[],
                messages=[{"role": "user", "content": [{"type": "text", "text": prompt}]}],
                max_tokens=TITLE_MAX_TOKENS,
            ),
            timeout=config.CHAT_TITLE_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001 — inclui timeout e LLMError
        logger.warning("[chat] titulo pelo modelo falhou; fica o titulo da resposta", exc_info=True)
        return fallback, None
    # Sem isto o custo sairia pela tabela de precos GLOBAL (a do modelo que responde,
    # 10x a do Luna): quem carimba o modelo no uso e quem chamou, nunca o parser.
    reply.usage.model = config.CHAT_TITLE_MODEL
    return (clean_title(reply.text) or fallback), reply.usage


# ---------------------------------------------------------------------------
# O loop
# ---------------------------------------------------------------------------
async def run_message(
    job: MessageJob,
    *,
    llm: LLMClient,
    store: ChatStore,
    sb: Any,
    today: Optional[date] = None,
) -> str:
    """Executa a mensagem ate o fim e devolve o status final gravado."""
    state = RunState()
    state.usage.model = job.model or active_model_name()
    try:
        await asyncio.wait_for(_run(job, state, llm=llm, store=store, sb=sb, today=today), timeout=config.CHAT_MAX_SECONDS)
    except asyncio.TimeoutError:
        state.status, state.failure_reason = "failed", "timeout"
        logger.warning("[chat] mensagem %s passou de %ss", job.message_id, config.CHAT_MAX_SECONDS)
    except asyncio.CancelledError:
        state.status, state.failure_reason = "cancelled", "task_cancelled"
        await _run_shielded(_cleanup(job, state, store=store, sb=sb))
        raise
    except LLMError as exc:
        state.status, state.failure_reason = "failed", "api"
        logger.warning("[chat] mensagem %s: %s", job.message_id, exc)
    except Exception:  # noqa: BLE001 — o worker nunca cai por causa de uma mensagem
        state.status, state.failure_reason = "failed", "internal"
        logger.exception("[chat] falha interna na mensagem %s", job.message_id)
    await _run_shielded(_cleanup(job, state, store=store, sb=sb))
    return state.status


async def _run_shielded(coro: Any) -> None:
    """Roda `coro` ate o fim mesmo que esta task receba cancel() (um ou varios)
    no meio; se recebeu, re-levanta CancelledError DEPOIS — a task termina
    cancelada, mas o cleanup terminou. Um cancel() nativo interrompe o `await`
    do shield, nao a future por tras dele: e so esperar de novo."""
    fut = asyncio.ensure_future(coro)
    cancelled = False
    while True:
        try:
            await asyncio.shield(fut)
            break
        except asyncio.CancelledError:
            cancelled = True
            if fut.done():
                break
    if cancelled:
        raise asyncio.CancelledError()


async def _run(job: MessageJob, state: RunState, *, llm: LLMClient, store: ChatStore, sb: Any, today: Optional[date]) -> None:
    # 1. escopo desta mensagem (re-resolvido a cada mensagem: dec. 13)
    sc = await asyncio.to_thread(scope_mod.open_scope, sb, job.user_id, job.pack_ids, job.action_type, config.CHAT_SCOPE_TTL_S)
    state.scope_token = sc.token
    if sc.is_empty:
        state.status, state.failure_reason = "failed", "pack_unavailable"
        state.content = "Nenhum dos packs desta conversa esta acessivel para voce agora."
        return

    # 2. prompt — com o criterio de validacao de QUEM PERGUNTA, lido a cada mensagem
    # (ele pode ter mudado nas Configuracoes desde a pergunta anterior)
    crit = await asyncio.to_thread(criteria_mod.resolve_criteria, sb, job.user_id, sc.action_key is not None,
                                   {p.pack_id: p.name for p in sc.packs}, sc.owners,
                                   (job.focus_start, job.focus_stop))
    # O critério dos packs também é lido a cada mensagem: o usuário pode ter mudado o cadastro.
    judgment = await asyncio.to_thread(judgment_tool.setup_line_for, sb, sc)
    system = build_system(sc, job.focus_start, job.focus_stop, today or datetime.now(timezone.utc).date(),
                          job.action_type_label, criteria=crit, judgment=judgment)
    tool_defs = tools.tool_definitions()
    rows = await asyncio.to_thread(store.load_history, job.conversation_id)
    messages = history_messages(rows_before_current(rows, job.message_id, job.user_text), config.CHAT_HISTORY_MAX_CHARS)
    # a pergunta entra UMA vez; se o historico termina em turno do usuario (nota
    # do sistema, pergunta antiga sem resposta), ela se junta a ele.
    _append_user_text(messages, job.user_text)

    # 3. voltas
    consecutive: dict[str, int] = {}
    forced_reason: Optional[str] = None     # 'max_turns' | 'tool_failures'
    last_text = ""
    max_turns = config.CHAT_MAX_TURNS
    for turn in range(1, max_turns + 1):
        state.turns = turn
        if await asyncio.to_thread(store.cancel_requested, job.conversation_id):
            state.status, state.failure_reason = "cancelled", "user"
            state.content = last_text
            return
        forced = forced_reason is not None or turn == max_turns
        if forced and forced_reason is None:
            forced_reason = "max_turns"
            _append_user_text(messages, FINAL_NUDGE_TURNS)
        reply: LLMReply = await llm.complete(
            system=system, tools=tool_defs, messages=messages,
            max_tokens=config.CHAT_MAX_OUTPUT_TOKENS,
            tool_choice=TOOL_CHOICE_NONE if forced else None,
        )
        state.calls += 1
        state.usage.add(reply.usage)
        if reply.text:
            last_text = reply.text
        if reply.content:
            messages.append({"role": "assistant", "content": reply.content})

        if reply.stop_reason == "max_tokens":
            state.status, state.failure_reason, state.content = "partial", "max_tokens", last_text
            return
        if forced or not reply.tool_uses:
            state.content = last_text
            if forced:
                state.status, state.failure_reason = "partial", forced_reason
            elif last_text:
                state.status, state.failure_reason = "complete", None
            else:
                state.status, state.failure_reason = "failed", "empty"
            return
        # orcamento de entrada: checado DEPOIS da chamada (so ai sabemos quanto custou)
        # e ANTES de gastar em ferramentas + outra chamada.
        if state.usage.input_total > config.CHAT_MAX_INPUT_TOKENS_PER_MESSAGE:
            state.content = last_text
            state.status = "partial" if last_text else "failed"
            state.failure_reason = "input_budget"
            return

        # 4. ferramentas (em serie: o sandbox tem uma conexao por processo)
        results: list[dict] = []
        for use in reply.tool_uses:
            outcome = await tools.execute_tool(use.name, use.input, sc, sb)
            if outcome.widget is not None:
                wid = f"lista-{sum(1 for c in state.tool_calls if c.get('widget')) + 1}"
                outcome.widget["id"] = wid
                # o que a tela precisa para abrir o anúncio (vídeo, detalhes) nos packs DESTA conversa
                outcome.widget["packs"] = [p.pack_id for p in sc.packs]
                if sc.action_key:
                    outcome.widget["evento"] = sc.action_key
                outcome.payload["widget"] = wid
            state.progress.append(outcome.progress_entry(len(state.progress) + 1))
            state.tool_calls.append(outcome.tool_call_entry())
            results.append({
                "type": "tool_result", "tool_use_id": use.id,
                "content": outcome.tool_result_content(), "is_error": not outcome.ok,
            })
            consecutive[use.name] = 0 if outcome.ok else consecutive.get(use.name, 0) + 1
        messages.append({"role": "user", "content": results})
        _mark_last_tool_result(messages)
        await asyncio.to_thread(store.update_message, job.message_id, {"progress": state.progress, "tool_calls": state.tool_calls})
        if any(n >= 3 for n in consecutive.values()) and forced_reason is None:
            forced_reason = "tool_failures"
            _append_user_text(messages, FINAL_NUDGE_FAILURES)
    # so chega aqui se max_turns == 1 e a volta forcada nao retornou (impossivel), ou por seguranca
    state.content = last_text
    state.status = "partial" if last_text else "failed"
    state.failure_reason = state.failure_reason or "max_turns"


def _append_user_text(messages: list[dict], text: str) -> None:
    """Acrescenta uma instrucao no ULTIMO turno do usuario (depois dos tool_results),
    ou cria um turno se o ultimo e do assistente."""
    if messages and messages[-1]["role"] == "user":
        messages[-1]["content"].append({"type": "text", "text": text})
    else:
        messages.append({"role": "user", "content": [{"type": "text", "text": text}]})


async def _cleanup(job: MessageJob, state: RunState, *, store: ChatStore, sb: Any) -> None:
    """Sempre roda, mesmo cancelado: grava o desfecho, solta o lease, apaga o escopo."""
    fields = {
        "status": state.status,
        "content": state.content or None,
        "failure_reason": state.failure_reason,
        "progress": state.progress,
        "tool_calls": state.tool_calls,
        "usage": state.usage_dict(),
        "completed_at": now_iso(),
    }
    steps = [
        ("update_message", lambda: store.update_message(job.message_id, fields)),
        ("release_lease", lambda: brakes.release_lease(store, job.user_id, job.message_id)),
        ("close_scope", lambda: scope_mod.close_scope(sb, state.scope_token)),
    ]
    if state.failure_reason == "pack_unavailable":
        # a conversa fica legivel, mas o campo e desabilitado ate o acesso voltar (6.5)
        steps.append(("conversation_status", lambda: store.update_conversation(job.conversation_id, {"status": "pack_unavailable"})))
    for label, fn in steps:
        try:
            await asyncio.to_thread(fn)
        except Exception:  # noqa: BLE001 — um passo do cleanup nao impede os outros
            logger.exception("[chat] cleanup %s falhou para %s", label, job.message_id)
    if job.needs_title and state.status in ("complete", "partial") and state.content:
        # Depois de gravar o desfecho, nunca antes: a resposta ja esta na tela enquanto
        # o titulo e escrito. O custo desta chamada entra separado no `usage` (modelo
        # diferente => preco diferente), com uma escrita a mais so na 1a mensagem.
        title, t_usage = await title_for(job.user_text, state.content)
        try:
            await asyncio.to_thread(store.set_title, job.conversation_id, title)
        except Exception:  # noqa: BLE001
            logger.exception("[chat] set_title falhou para %s", job.conversation_id)
        if t_usage is not None:
            usage = {**fields["usage"], "title": {**t_usage.as_dict(), "model": config.CHAT_TITLE_MODEL}}
            try:
                await asyncio.to_thread(store.update_message, job.message_id, {"usage": usage})
            except Exception:  # noqa: BLE001 — o custo do titulo nao vale derrubar nada
                logger.exception("[chat] usage do titulo nao gravado para %s", job.message_id)
    logger.info(
        "[chat] mensagem %s -> %s (%s) voltas=%s chamadas=%s in=%s out=%s cache_r=%s custo=%.4f",
        job.message_id, state.status, state.failure_reason or "-", state.turns, state.calls,
        state.usage.input_tokens, state.usage.output_tokens, state.usage.cache_read_input_tokens, state.usage.cost_usd(),
    )
