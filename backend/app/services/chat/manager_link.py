"""Link "Ver no Manager": abre a tela, em outra aba, com os packs, o período, o evento e os
filtros de uma resposta do chat. Quem lê a URL é frontend/lib/manager/managerLink.ts.

`regras` é a árvore do motor de regra da tela ({logic, conditions: [folha | grupo]}, folha =
{type: "condition", field, operator, value}): o Manager filtra com ela, então a lista de lá
bate com a do chat sem conta nova — inclusive "OU" e grupos.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Optional
from urllib.parse import quote, urlencode

from app.services.chat.scope import ChatScope


def rule_tree(leaves: list[dict], logic: str = "AND") -> dict:
    """Folhas {field, operator, value} -> árvore da tela."""
    return {"logic": logic, "conditions": [{"type": "condition", **leaf} for leaf in leaves]}


def manager_link(scope: ChatScope, start: date, stop: date, *, tab: str = "por-anuncio",
                 rules: Optional[dict] = None) -> str:
    params = {
        "packs": ",".join(p.pack_id for p in scope.packs),
        "inicio": start.isoformat(),
        "fim": stop.isoformat(),
        "tab": tab,
    }
    if scope.action_key:
        params["evento"] = scope.action_key
    if rules and rules.get("conditions"):
        params["regras"] = json.dumps(rules, ensure_ascii=False, separators=(",", ":"))
    # quote (não quote_plus): espaço vira %20, e nada de "(" ou ")" cru para quebrar o link do markdown.
    return "/manager?" + urlencode(params, quote_via=lambda s, *_: quote(s, safe=""))
