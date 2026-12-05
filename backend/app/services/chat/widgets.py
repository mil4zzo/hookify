"""Widgets do Chat Analista: a tabela que a TELA desenha a partir do resultado da ferramenta.

O modelo não redigita a lista: a ferramenta devolve as linhas, o loop dá um id ao widget
(`lista-1`, `lista-2`… por mensagem) e o modelo escreve `{{lista-1}}` sozinho numa linha
onde a tabela entra. O widget fica gravado em `chat_messages.tool_calls[i].widget` (jsonb
que já existia — nenhuma migration), e quem desenha é frontend/components/chat/ChatListWidget.

Número na tela = número que veio do banco: o modelo não tem como errar ao copiar.
"""
from __future__ import annotations

from typing import Any, Optional

# tipo de coluna: money (na moeda da linha), percent (já em %), number
Column = tuple[str, str, str]   # (campo, rótulo, tipo)
MAX_ROWS = 50


def ad_list(columns: list[Column], rows: list[dict], total: Optional[int], link: Optional[str],
            aviso: Optional[str] = None) -> dict:
    keep = ["nome", "moeda", *(c[0] for c in columns)]
    w: dict[str, Any] = {
        "type": "lista_anuncios",
        "colunas": [{"campo": c, "rotulo": r, "tipo": t} for c, r, t in columns],
        "linhas": [{k: row.get(k) for k in keep if row.get(k) is not None} for row in rows[:MAX_ROWS]],
        "total": total,
    }
    if link:
        w["ver_no_manager"] = link
    if aviso:
        w["aviso"] = aviso
    return w


def as_text(widget: dict) -> str:
    """A tabela em markdown, para o HISTÓRICO: na pergunta seguinte o modelo lê o que a
    pessoa viu, não um `{{lista-1}}` vazio."""
    cols = widget.get("colunas") or []
    head = "| Anúncio | " + " | ".join(c["rotulo"] for c in cols) + " |"
    sep = "|---|" + "---:|" * len(cols)
    lines = [head, sep]
    for r in widget.get("linhas") or []:
        vals = []
        for c in cols:
            v = r.get(c["campo"])
            vals.append("—" if v is None else f"{v}%" if c["tipo"] == "percent" else str(v))
        lines.append(f"| {r.get('nome', '')} | " + " | ".join(vals) + " |")
    total = widget.get("total")
    if total is not None:
        lines.append(f"({len(widget.get('linhas') or [])} de {total} mostrados; botão Ver no Manager embaixo)")
    return "\n".join(lines)
