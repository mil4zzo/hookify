"""Link "Ver no Manager": abre a tela, em outra aba, com os packs, o período, o evento e os
filtros de uma resposta do chat. Quem lê a URL é frontend/lib/manager/managerLink.ts.

`regras` são folhas do motor de regra da tela ({field, operator, value}): o Manager filtra
com elas, então a lista de lá bate com a do chat sem conta nova.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Sequence
from urllib.parse import quote, urlencode

from app.services.chat.scope import ChatScope


def manager_link(scope: ChatScope, start: date, stop: date, *, tab: str = "por-anuncio",
                 rules: Sequence[dict] = ()) -> str:
    params = {
        "packs": ",".join(p.pack_id for p in scope.packs),
        "inicio": start.isoformat(),
        "fim": stop.isoformat(),
        "tab": tab,
    }
    if scope.action_key:
        params["evento"] = scope.action_key
    if rules:
        params["regras"] = json.dumps(list(rules), ensure_ascii=False, separators=(",", ":"))
    # quote (não quote_plus): espaço vira %20, e nada de "(" ou ")" cru para quebrar o link do markdown.
    return "/manager?" + urlencode(params, quote_via=lambda s, *_: quote(s, safe=""))
