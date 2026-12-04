"""Conferência automática: as métricas comuns do chat dão o MESMO número que o Manager.

O QUE CONFERE
O chat responde as métricas comuns (gasto, cliques, CTR, CPM, hook, hold, leads, MQL,
resultados...) com SQL sobre as views do schema `chat`, seguindo as fórmulas do
dicionário. A tela lê da função do Manager. São dois caminhos para o mesmo número; este
módulo roda os dois sobre os mesmos anúncios e compara, métrica a métrica.

COMO (os caminhos de verdade, em produção)
- Tela: `chat_manager_rankings` (196/197), que chama a função do Manager EM USO como o
  ator. Quando o Manager troca de versão, a 196/197 troca junto (test_chat_lead_economics
  cobra), então esta conferência sempre mira a função que a tela usa.
- Chat: as views lidas COMO `chat_readonly` (CHAT_DATABASE_URL), com o token do escopo —
  o mesmo papel, a mesma conexão e a mesma regra do sandbox.
- Cenários: os 2 packs atualizados mais recentemente + 1 pack compartilhado lido pelo
  convidado; os últimos 14 dias de cada; por variação (ad_id) e por nome (ad_name).

QUANDO: ao fim de todo deploy (deploy/deploy.sh). À mão, de dentro do container:
    docker exec hookify-backend python -m app.services.chat.parity
Saída 0 = zero divergências; 1 = divergência; 2 = não deu para conferir.

FORA DAQUI: o critério de validação (precisa do avaliador TS da tela —
supabase/tests/150_criterio_diferencial.py, à mão) e a economia do lead (fixture de
paridade, test_lead_economics_compute.py, a cada commit). Também não confere o SQL que o
MODELO escreve: só que as views e as fórmulas do dicionário dão o número da tela.
Base: supabase/tests/150_diferencial.py (o mesmo diferencial, no laboratório).
"""
from __future__ import annotations

import asyncio
import json
import math
import sys
from datetime import date, timedelta
from typing import Any, Optional

TOL = 1e-6
WINDOW_DAYS = 14
_VIDEO_RPC = ("plays", "video_total_thruplays", "hook", "hold_rate", "video_watched_p50", "video_watched_p75", "scroll_stop")
_VIDEO_VIEW = ("plays", "thruplays", "hook_wsum", "hold_wsum", "p50_wsum", "p75_wsum", "scroll_stop_wsum")
_VIDEO_CHECKS = ("plays", "thruplays", "hook", "hold_rate", "video_watched_p50", "video_watched_p75", "scroll_stop")

VIEW_SQL = """
select coalesce(jsonb_agg(t), '[]'::jsonb) from (
  select {key} k,
    case max(case tipo_midia when 'video' then 2 when 'image' then 1 else 0 end)
      when 2 then 'video' when 1 then 'image' end tipo,
    sum(spend) spend, sum(impressions) impressions, sum(clicks) clicks,
    sum(inline_link_clicks) inline_link_clicks, sum(lpv) lpv, sum(plays) plays,
    sum(thruplays) thruplays, sum(reach) reach, sum(resultados) resultados,
    sum(hook_wsum) hook_wsum, sum(hold_wsum) hold_wsum, sum(p50_wsum) p50_wsum,
    sum(p75_wsum) p75_wsum, sum(scroll_stop_wsum) scroll_stop_wsum, sum(freq_wsum) freq_wsum,
    sum(leads) leads, sum(leadscore_soma) leadscore_soma, sum(mql) mql
  from chat.ad_daily where dia between $1 and $2 group by {key}) t
"""


def _num(x: Any) -> float:
    return 0.0 if x is None else float(x)


def _close(a: Any, b: Any) -> bool:
    a, b = _num(a), _num(b)
    return abs(a - b) <= TOL * max(1.0, abs(a), abs(b))


def _ratio(n: Any, d: Any) -> Optional[float]:
    return None if not _num(d) else _num(n) / _num(d)


def _round_half_up(x: float) -> int:
    """round() do Postgres (metade para cima); o do Python é bancário (2.5 -> 2)."""
    return int(math.floor(x + 0.5))


def _media(x: Any) -> Optional[str]:
    return None if x in (None, "", "unknown") else str(x)


def compare(rpc_rows: dict[str, dict], view_rows: dict[str, dict], *, action_key: Optional[str],
            mql_cut: Optional[float], header_sums: dict) -> list[tuple[str, str, str]]:
    """Linhas da tela × linhas do chat (mesma chave) → divergências (anúncio, métrica, detalhe).

    Convenção única aceita (a mesma do diferencial da 150): razão sem denominador é 0 na
    tela e NULL no chat.
    """
    bad: list[tuple[str, str, str]] = []
    for k in sorted(set(view_rows) - set(rpc_rows)):
        bad.append((k, "lista", "no chat com entrega, ausente na tela"))
    for k in sorted(set(rpc_rows) - set(view_rows)):
        # Só no inventário da tela (ativo sem entrega na janela): tem de vir zerado.
        r = rpc_rows[k]
        nonzero = {m: r.get(m) for m in ("spend", "impressions", "clicks", "plays", "lpv", "reach") if _num(r.get(m))}
        if nonzero:
            bad.append((k, "lista", f"na tela com numero e sem entrega no chat: {nonzero}"))

    for k, r in rpc_rows.items():
        v = view_rows.get(k)
        if v is None:
            continue
        checks: dict[str, tuple[Any, Any]] = {
            "spend": (r.get("spend"), v["spend"]),
            "impressions": (r.get("impressions"), v["impressions"]),
            "clicks": (r.get("clicks"), v["clicks"]),
            "inline_link_clicks": (r.get("inline_link_clicks"), v["inline_link_clicks"]),
            "lpv": (r.get("lpv"), v["lpv"]),
            "plays": (r.get("plays"), v["plays"]),
            "thruplays": (r.get("video_total_thruplays"), v["thruplays"]),
            "reach": (r.get("reach"), v["reach"]),
            "results": ((r.get("conversions") or {}).get(action_key, 0) if action_key else 0, v["resultados"]),
            "hook": (r.get("hook"), _ratio(v["hook_wsum"], v["plays"])),
            "hold_rate": (r.get("hold_rate"), _ratio(v["hold_wsum"], v["plays"])),
            "video_watched_p50": (r.get("video_watched_p50"), _round_half_up(_num(_ratio(v["p50_wsum"], v["plays"])))),
            "video_watched_p75": (r.get("video_watched_p75"), _round_half_up(_num(_ratio(v["p75_wsum"], v["plays"])))),
            "scroll_stop": (r.get("scroll_stop"), _ratio(v["scroll_stop_wsum"], v["plays"])),
            "frequency": (r.get("frequency"), _ratio(v["freq_wsum"], v["impressions"])),
            "ctr": (r.get("ctr"), _ratio(v["clicks"], v["impressions"])),
            "website_ctr": (r.get("website_ctr"), _ratio(v["inline_link_clicks"], v["impressions"])),
            "connect_rate": (r.get("connect_rate"), _ratio(v["lpv"], v["inline_link_clicks"])),
            "cpm": (r.get("cpm"), None if not _num(v["impressions"]) else _num(v["spend"]) * 1000 / _num(v["impressions"])),
        }
        hist = r.get("leadscore_histogram") or {}
        checks["leads"] = (sum(int(q) for q in hist.values()), v["leads"])
        checks["leadscore_soma"] = (sum(float(s) * int(q) for s, q in hist.items()), v["leadscore_soma"])
        if mql_cut is None:
            if v["mql"] is not None:
                bad.append((k, "mql", f"sem corte, mas o chat deu {v['mql']}"))
        else:
            checks["mql"] = (sum(int(q) for s, q in hist.items() if float(s) >= mql_cut), v["mql"])
        if _media(r.get("media_type")) != _media(v.get("tipo")):
            bad.append((k, "tipo_midia", f"tela={r.get('media_type')} chat={v.get('tipo')}"))
        # Imagem: métrica de vídeo não se aplica. Chat entrega NULL; tela entrega 0.
        if v.get("tipo") == "image":
            for vk in _VIDEO_VIEW:
                if v[vk] is not None:
                    bad.append((k, vk, f"imagem com {vk}={v[vk]} no chat (devia ser NULL)"))
            for rk in _VIDEO_RPC:
                if _num(r.get(rk)):
                    bad.append((k, rk, f"imagem com {rk}={r.get(rk)} na tela (devia ser 0)"))
            for ck in _VIDEO_CHECKS:
                checks.pop(ck, None)
        for name, (a, b) in checks.items():
            if not _close(a, b):
                bad.append((k, name, f"tela={a} chat={b}"))

    for name, col in (("spend", "spend"), ("results", "resultados")):
        total = sum(_num(v[col]) for v in view_rows.values())
        if not _close(header_sums.get(name), total):
            bad.append(("TOTAL", name, f"tela={header_sums.get(name)} chat={total}"))
    return bad


# ---------------------------------------------------------------------------
# Execução em produção
# ---------------------------------------------------------------------------
def _scenarios(sb: Any) -> list[dict]:
    """2 packs atualizados mais recentemente (dono lendo) + 1 compartilhado (convidado lendo)."""
    cols = "id,user_id,name,date_start,date_stop,conversion_types"
    recent = (date.today() - timedelta(days=30)).isoformat()
    own = (sb.table("packs").select(cols).gte("date_stop", recent).not_.is_("last_refreshed_at", "null")
           .order("last_refreshed_at", desc=True).limit(2).execute().data or [])
    out = [{**p, "actor": p["user_id"], "label": "pack proprio"} for p in own]
    shares = sb.table("pack_shares").select("pack_id,grantee_id").eq("role", "viewer").limit(20).execute().data or []
    if shares:
        packs = {p["id"]: p for p in (sb.table("packs").select(cols).in_("id", [s["pack_id"] for s in shares])
                                      .gte("date_stop", recent).execute().data or [])}
        for s in shares:
            if s["pack_id"] in packs:
                out.append({**packs[s["pack_id"]], "actor": s["grantee_id"], "label": "pack compartilhado (convidado)"})
                break
    return out


def _event_keys(conversion_types: Any) -> list[str]:
    return [ev if ev.startswith(("conversion:", "action:")) else f"conversion:{ev}"
            for ev in (conversion_types or []) if ev]


# O evento do pack com MAIS volume na janela: com um evento sem dado, "resultados" seria
# 0 = 0 e a conferência não provaria nada.
TOP_EVENT_SQL = """
select evento from chat.ad_daily_events where dia between $1 and $2 and evento = any($3::text[])
group by evento order by sum(valor) desc nulls last limit 1
"""


async def _chat_query(token: str, sql: str, *args: Any) -> Any:
    """Uma consulta COMO chat_readonly, com o token do escopo — o caminho do sandbox."""
    import asyncpg

    from app.core import config

    conn = await asyncpg.connect(config.CHAT_DATABASE_URL, statement_cache_size=0, timeout=15)
    try:
        async with conn.transaction(readonly=True):
            await conn.execute("SET LOCAL statement_timeout = '30s'")
            await conn.fetchval("select set_config('app.chat_scope_token', $1, true)", token)
            return await conn.fetchval(sql, *args)
    finally:
        await conn.close()


def run_scenario(sb: Any, sc: dict) -> tuple[int, list[str]]:
    from app.services.chat import scope as chat_scope
    from app.services.manager_columns import as_row_payload

    probe = chat_scope.open_scope(sb, sc["actor"], [sc["id"]], None, 600)
    if not probe.token or not probe.fence_stop:
        return 0, [f"{sc['label']} {sc['name']}: escopo vazio (pulado)"]
    de = probe.fence_stop
    ds = max(probe.fence_start, de - timedelta(days=WINDOW_DAYS - 1))
    try:
        action = asyncio.run(_chat_query(probe.token, TOP_EVENT_SQL, ds, de, _event_keys(sc.get("conversion_types"))))
    finally:
        chat_scope.close_scope(sb, probe.token)
    opened = chat_scope.open_scope(sb, sc["actor"], [sc["id"]], action, 600)
    lines: list[str] = []
    total = 0
    try:
        for grain, key in (("ad_id", "ad_id"), ("ad_name", "anuncio")):
            res = sb.rpc("chat_manager_rankings", {
                "p_token": opened.token, "p_actor_id": sc["actor"], "p_date_start": ds.isoformat(),
                "p_date_stop": de.isoformat(), "p_group_by": grain, "p_pack_ids": [sc["id"]],
                "p_action_type": opened.action_key, "p_limit": 20000,
            }).execute()
            payload = as_row_payload(res.data)
            rpc = {(r["ad_id"] if grain == "ad_id" else r["group_key"]): r for r in payload.get("data") or []}
            raw = asyncio.run(_chat_query(opened.token, VIEW_SQL.format(key=key), ds, de))
            view = {r["k"]: r for r in (json.loads(raw) if isinstance(raw, (str, bytes)) else (raw or []))}
            bad = compare(rpc, view, action_key=opened.action_key, mql_cut=opened.mql_cut,
                          header_sums=(payload.get("header_aggregates") or {}).get("sums") or {})
            total += len(bad)
            lines.append(f"{sc['label']} '{sc['name']}' {ds}..{de} por {grain}: {len(rpc)} na tela, "
                         f"{len(view)} no chat, evento={opened.action_key}, corte MQL={opened.mql_cut} -> "
                         f"{len(bad)} divergencia(s)")
            lines += [f"   DIVERGE {b}" for b in bad[:15]]
    finally:
        chat_scope.close_scope(sb, opened.token)
    return total, lines


def main() -> int:
    import logging

    from app.core import config
    from app.core.supabase_client import get_supabase_service

    logging.disable(logging.INFO)  # o log do httpx abafaria o resultado
    if not config.CHAT_DATABASE_URL:
        print("Conferencia chat x Manager: PULADA (sem CHAT_DATABASE_URL)")
        return 0
    sb = get_supabase_service()
    total, ok = 0, 0
    for sc in _scenarios(sb):
        try:
            n, lines = run_scenario(sb, sc)
        except Exception as exc:  # noqa: BLE001 — um cenário que cai não esconde os outros
            print(f"{sc['label']} '{sc['name']}': NAO CONFERIDO ({type(exc).__name__}: {str(exc)[:200]})")
            continue
        ok += 1
        total += n
        print("\n".join(lines))
    if not ok:
        print("Conferencia chat x Manager: NAO CONFERIDA (nenhum cenario rodou)")
        return 2
    print(f"Conferencia chat x Manager: {'OK - zero divergencias' if total == 0 else f'FALHOU - {total} divergencia(s)'}")
    return 0 if total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
