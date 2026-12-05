"""Ferramenta `show_video` do Chat Analista: o vídeo de UM anúncio tocando no chat, com a
curva de retenção ao lado ("onde o X perde gente?") ou a transcrição com o tempo de cada
frase ("o que o X fala no começo?").

A curva a TELA busca (a mesma da tela de detalhes, `video_play_curve_actions` por nome no
período): ela não passa pelo modelo. O modelo recebe os números que a resumem — hook
(fica até 3 s), scroll stop, hold e 50%/75% — e a transcrição, que é o que ele comenta.
"""
from __future__ import annotations

import time
from typing import Any

from app.services.chat import media, sandbox
from app.services.chat.criteria import metric_specs
from app.services.chat.lead_economics_tool import _InputError, _periods
from app.services.chat.list_ads_tool import _shown, top_variation
from app.services.chat.scope import ChatScope

TOOL_NAME = "show_video"
_KEYS = ["hook", "scroll_stop", "hold_rate", "video_watched_p50", "video_watched_p75", "plays", "spend"]

TOOL_DEFINITION: dict = {
    "name": TOOL_NAME,
    "description": (
        "Mostra o VIDEO de um anuncio (pelo NOME) tocando no chat. modo 'retencao': com a curva de "
        "retencao ao lado (para 'onde perde gente?', 'o hook segura?'); voce recebe hook, scroll stop, "
        "hold e 50%/75%. modo 'transcricao': com o texto falado e o segundo de cada frase (para 'o que "
        "ele fala no comeco?'); voce recebe as frases. So anuncio de video."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "anuncio": {"type": "string", "description": "Nome exato (coluna `anuncio`)."},
            "modo": {"type": "string", "enum": ["retencao", "transcricao"]},
            "inicio": {"type": "string", "description": "AAAA-MM-DD (o periodo da conversa se a pergunta nao der outro)."},
            "fim": {"type": "string", "description": "AAAA-MM-DD, inclusivo."},
        },
        "required": ["anuncio", "modo", "inicio", "fim"],
    },
}


def _sql() -> str:
    specs = metric_specs()
    cols = ", ".join(f'({specs[k].formula}) as "{k}"' for k in _KEYS)
    return (f"select {cols}, not coalesce(bool_and(tipo_midia = 'image'), false) as video\n"
            "from ad_daily where dia between $1::date and $2::date and anuncio = $3")


async def run(scope: ChatScope, sb: Any, inp: dict) -> tuple[dict, dict]:
    periods, notes = _periods({"inicio": inp.get("inicio"), "fim": inp.get("fim")}, scope)
    start, stop = periods[0]
    name = str(inp.get("anuncio") or "").strip()
    mode = inp.get("modo")
    if not name:
        raise _InputError("Informe `anuncio`: o nome exato da coluna `anuncio`.")
    if mode not in ("retencao", "transcricao"):
        raise _InputError("`modo` e 'retencao' ou 'transcricao'.")
    res = await sandbox.run_query(_sql(), scope.token, [start, stop, name])
    if not res.ok:
        raise RuntimeError(f"{res.sqlstate}: {res.error}")
    row = res.rows[0] if res.rows else {}
    if not row.get("spend") and not row.get("plays"):
        raise _InputError(f"'{name}' nao teve entrega no periodo. Confira o nome exato (coluna `anuncio`) ou o periodo.")
    if not row.get("video"):
        raise _InputError(f"'{name}' e imagem: nao ha video para tocar.")
    specs = metric_specs()
    nums = {k: _shown(row.get(k), specs[k].ratio) for k in _KEYS}
    ids = await top_variation(scope, [name], start, stop)
    ad_id = ids.get(name)
    thumbs = await media.thumbnails(sb, scope.owners, [ad_id] if ad_id else [])

    widget: dict[str, Any] = {"type": "video", "modo": mode, "nome": name, "inicio": start.isoformat(),
                              "fim": stop.isoformat(), "hook": nums["hook"], "hold_rate": nums["hold_rate"]}
    for k, v in (("ad_id", ad_id), ("thumb", thumbs.get(ad_id or ""))):
        if v:
            widget[k] = v
    payload: dict[str, Any] = {"anuncio": name, "inicio": start.isoformat(), "fim": stop.isoformat(),
                               "metricas_em_pct_ou_segundos": nums}
    if mode == "transcricao":
        segs = await media.transcript_segments(sb, scope.owners, name)
        if not segs:
            raise _InputError(f"'{name}' ainda nao tem transcricao pronta. Ela e pedida na tela de detalhes do anuncio.")
        widget["segmentos"] = segs
        payload["frases"] = [f"{s['s'] // 60}:{s['s'] % 60:02d} {s['texto']}" for s in segs]
    if notes:
        payload["nota"] = " ".join(notes)
    return payload, widget


async def execute(scope: ChatScope, sb: Any, inp: dict, outcome_cls: Any) -> Any:
    t0 = time.perf_counter()
    summary = {k: inp.get(k) for k in ("anuncio", "modo", "inicio", "fim") if inp.get(k) is not None}
    purpose = "lendo a transcricao do video" if inp.get("modo") == "transcricao" else "abrindo o video com a retencao"

    def _ms() -> int:
        return int((time.perf_counter() - t0) * 1000)

    if not scope.token:
        return outcome_cls(TOOL_NAME, False, {"error": "Nenhum pack acessivel nesta conversa."}, _ms(), purpose,
                           error="sem escopo", input_summary=summary)
    try:
        payload, widget = await run(scope, sb, inp)
    except (_InputError, RuntimeError) as exc:
        return outcome_cls(TOOL_NAME, False, {"error": str(exc)}, _ms(), purpose, error=str(exc), input_summary=summary)
    return outcome_cls(TOOL_NAME, True, payload, _ms(), purpose, rows=1, input_summary=summary, widget=widget)
