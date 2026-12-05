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
_NEUTRAL = {"spend", "impressions", "reach", "plays", "thruplays", "frequency", "clicks", "lpv"}


def better(key: str) -> Optional[str]:
    """Que lado é bom: custo menor, taxa maior; volume (gasto, alcance) não tem lado."""
    if key in _NEUTRAL:
        return None
    return "menor" if key.startswith("cp") else "maior"


def ad_list(columns: list[Column], rows: list[dict], total: Optional[int], link: Optional[str],
            aviso: Optional[str] = None, *, destaque: Optional[str] = None,
            formato: Optional[str] = None, media: Any = None) -> dict:
    """Ranking (padrão): numerado, o número de `destaque` grande à direita e as outras colunas
    em pastilhas; linha com `ad_id` ganha miniatura com play. `formato="barras"`: barras do
    `destaque` com a `media` do período marcada."""
    keep = ["nome", "moeda", "ad_id", "thumb", *(c[0] for c in columns)]
    w: dict[str, Any] = {
        "type": "lista_anuncios",
        "colunas": [{"campo": c, "rotulo": r, "tipo": t} for c, r, t in columns],
        "linhas": [{k: row.get(k) for k in keep if row.get(k) is not None} for row in rows[:MAX_ROWS]],
        "total": total,
    }
    melhor = better(destaque) if destaque else None
    for k, v in (("ver_no_manager", link), ("aviso", aviso), ("destaque", destaque), ("formato", formato), ("media", media),
                 ("melhor", melhor)):
        if v is not None:
            w[k] = v
    return w


def _fmt(v: Any, tipo: str) -> str:
    return "—" if v is None else f"{v}%" if tipo == "percent" else str(v)


def _table(first: str, cols: list[dict], rows: list[tuple[str, dict]]) -> list[str]:
    lines = [f"| {first} | " + " | ".join(c["rotulo"] for c in cols) + " |", "|---|" + "---:|" * len(cols)]
    for name, values in rows:
        lines.append(f"| {name} | " + " | ".join(_fmt(values.get(c["campo"]), c["tipo"]) for c in cols) + " |")
    return lines


def as_text(widget: dict) -> str:
    """O widget em texto, para o HISTÓRICO: na pergunta seguinte o modelo lê o que a
    pessoa viu, não um `{{lista-1}}` vazio."""
    kind = widget.get("type")
    if kind == "anuncios":
        cols = widget.get("metricas") or []
        rows = [(str(a.get("nome", "")), a.get("valores") or {}) for a in widget.get("anuncios") or []]
        rows.append(("(período inteiro)", widget.get("media") or {}))
        return "\n".join(_table("Anúncio", cols, rows))
    if kind == "serie":
        cols = widget.get("metricas") or []
        rows = [(str(p.get("dia", "")), p) for p in widget.get("pontos") or []]
        rows += [("(período)", widget.get("periodo") or {}), ("(anterior)", widget.get("anterior") or {})]
        return "\n".join(["[gráfico por dia]", *_table("Dia", cols, rows)])
    if kind == "video":
        head = f"[vídeo de {widget.get('nome', '')}, hook {_fmt(widget.get('hook'), 'percent')}]"
        segs = widget.get("segmentos") or []
        return "\n".join([head, *(f"{s.get('s', 0) // 60}:{s.get('s', 0) % 60:02d} {s.get('texto', '')}" for s in segs)])
    cols = widget.get("colunas") or []
    lines = _table("Anúncio", cols, [(str(r.get("nome", "")), r) for r in widget.get("linhas") or []])
    total = widget.get("total")
    if total is not None:
        lines.append(f"({len(widget.get('linhas') or [])} de {total} mostrados; botão Ver no Manager embaixo)")
    return "\n".join(lines)
