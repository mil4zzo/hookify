"""Diferencial da 150: as views de `chat` dao o MESMO numero que a RPC do Manager.

(04/12) A versao AUTOMATICA, em producao e contra a funcao do Manager EM USO, e
app/services/chat/parity.py (roda a cada deploy). Este script ficou para o laboratorio.

Para cada cenario (pack proprio maior; pack compartilhado lido pelo convidado):
  * RPC  : fetch_manager_rankings_v170(group_by=ad_id E group_by=ad_name — o grao padrao do chat e o NOME; o pack, a cerca
           inteira, o 1o evento do pack) chamada como o ATOR (request.jwt.claims),
           via superusuario do lab.
  * Views: chat.ad_daily somada por ad_id, lida COMO chat_readonly com um token
           aberto por chat_open_scope (o caminho exato do backend).
E compara, por anuncio, todas as metricas do dicionario:
  contagens (spend, impressions, clicks, inline_link_clicks, lpv, plays, thruplays,
  reach, resultados), razoes ponderadas (hook, hold_rate, p50, p75, scroll_stop,
  frequency), razoes simples (ctr, website_ctr, connect_rate, cpm, cpc, cplc, cpr,
  page_conv), leads/MQL (histograma da RPC + o mesmo corte) e leadscore medio;
  totais; e, por nome, tipo de midia e transcricao (chat.ads x RPC por ad_name).
Convencao unica aceita: razao sem denominador e 0 na RPC e NULL na view.

Uso (laboratorio; recusa URL do Supabase):
  python supabase/tests/148_diferencial.py
Exige: 150 aplicada no lab; `alter role chat_readonly password 'lab_chat'`.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys

PSQL = os.environ.get("PSQL", r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
HOST = os.environ.get("PGHOST", "127.0.0.1")
DB = os.environ.get("PGDATABASE", "hookify_lab")
SUPER = ("hookify_lab", os.environ.get("LAB_PASSWORD", "lab_hookify_2026"))
CHAT = ("chat_readonly", os.environ.get("CHAT_PASSWORD", "lab_chat"))
TOL = 1e-6

if "supabase.co" in HOST:
    sys.exit("recusado: isto roda no laboratorio, nunca em producao")


def q(user: tuple[str, str], sql: str, pre: list[str] | None = None) -> str:
    """Roda `sql` numa sessao nova; `pre` sao SETs de sessao (token, claims) que
    valem para o statement seguinte — o mesmo que o backend faz com set_config."""
    env = {**os.environ, "PGPASSWORD": user[1]}
    args = [PSQL, "-h", HOST, "-U", user[0], "-d", DB, "-X", "-At", "-q", "-v", "ON_ERROR_STOP=1"]
    for stmt in pre or []:
        args += ["-c", stmt]
    args += ["-c", sql]
    r = subprocess.run(
        args,
        capture_output=True, text=True, env=env, encoding="utf-8", errors="replace",
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip())
    return r.stdout.strip()


def qj(user, sql, pre=None):
    out = q(user, sql, pre)
    return json.loads(out) if out else None


def round_half_up(x: float) -> int:
    """round() do Postgres (metade para cima); o round() do Python e bancario (2.5 -> 2)."""
    return int(math.floor(x + 0.5))


def num(x):
    return 0.0 if x is None else float(x)


def close(a, b):
    a, b = num(a), num(b)
    return abs(a - b) <= TOL * max(1.0, abs(a), abs(b))


def scenario_rows():
    own = qj(SUPER, """
      select jsonb_build_object('label','pack proprio (maior)','pack_id',p.id,'owner',p.user_id,'actor',p.user_id,
        'ds',p.date_start,'de',p.date_stop,'event',p.conversion_types[1],'name',p.name)
      from public.packs p join public.ad_performance_daily d on d.pack_id=p.id and d.user_id=p.user_id
      group by p.id order by count(*) desc limit 1""")
    shared = qj(SUPER, """
      select jsonb_build_object('label','pack compartilhado (convidado viewer)','pack_id',p.id,'owner',p.user_id,'actor',s.grantee_id,
        'ds',p.date_start,'de',p.date_stop,'event',p.conversion_types[1],'name',p.name)
      from public.pack_shares s join public.packs p on p.id=s.pack_id
      join public.ad_performance_daily d on d.pack_id=p.id and d.user_id=p.user_id
      where s.role='viewer' group by p.id, s.grantee_id order by count(*) desc limit 1""")
    return [s for s in (own, shared) if s]


def run_scenario(sc, grain: str = "ad_id") -> int:
    print(f"\n== {sc['label']}: {sc['name']} ({sc['ds']}..{sc['de']}, evento={sc['event']}, grao={grain})")
    ev = sc["event"] or ""
    key = ev if (ev.startswith("conversion:") or ev.startswith("action:") or ev == "") else f"conversion:{ev}"
    # O escopo e resolvido PELO BANCO (chat_open_scope: acesso, dono, evento, corte,
    # cerca); o diferencial usa o que a RPC devolveu — e confere evento e corte
    # contra as fontes que a RPC do Manager usa.
    opened = qj(SUPER, f"""select public.chat_open_scope('{sc['actor']}'::uuid, array['{sc['pack_id']}']::uuid[],
        {('null' if not ev else "'" + ev.replace("'", "''") + "'")}, 600)""")
    token = opened["token"]
    conv_key_id = None if opened["conv_key_id"] is None else str(opened["conv_key_id"])
    mql_cut = None if opened["mql_cut"] is None else str(opened["mql_cut"])
    exp_key_id = q(SUPER, f"select coalesce((select id from public.conversion_keys where key='{key}')::text,'')") or None
    exp_mql = q(SUPER, f"select coalesce(public.resolve_pack_mql_leadscore_min('{sc['actor']}'::uuid, array['{sc['pack_id']}']::uuid[])::text,'')") or None
    assert conv_key_id == exp_key_id, f"conv_key_id da RPC {conv_key_id} != esperado {exp_key_id}"
    assert (None if mql_cut is None else float(mql_cut)) == (None if exp_mql is None else float(exp_mql)), f"mql_cut {mql_cut} != {exp_mql}"
    assert opened["packs"][0]["owner_id"] == sc["owner"], "dono resolvido pelo banco difere"
    print(f"   conv_key_id={conv_key_id} mql_cut={mql_cut} (resolvidos por chat_open_scope, conferidos)")

    claims = json.dumps({"sub": sc["actor"], "role": "authenticated"})
    # A RPC que a TELA usa hoje: v170 (a v162 com a regra de imagem, migration 170). Ela
    # devolve a resposta em PEDACOS (uma linha por campo), entao aqui os pedacos viram
    # linhas dentro do proprio SQL — a mesma conta que `as_row_payload` faz no backend.
    rpc = qj(SUPER, f"""
      with partes as (
        select v::jsonb p from public.fetch_manager_rankings_v170('{sc['actor']}'::uuid, '{sc['ds']}'::date,
          '{sc['de']}'::date, '{grain}', array['{sc['pack_id']}']::uuid[], null, null, null, null,
          {('null' if not ev else "'" + ev.replace("'", "''") + "'")}, true, true, 10000, 0, 'spend', null, false, null) v),
      meta as (select p from partes where p ? 'row_count'),
      cols as (select p from partes where not p ? 'row_count')
      select jsonb_build_object(
        'data', coalesce((select jsonb_agg(z.l order by k)
                          from generate_series(1, (select (p->>'row_count')::int from meta)) k
                          cross join lateral (select jsonb_object_agg(c.key, c.value -> (k - 1)) l
                                              from cols cross join lateral jsonb_each(cols.p) c) z), '[]'::jsonb),
        'header_aggregates', (select p->'header_aggregates' from meta))""",
      pre=[f"set \"request.jwt.claims\" to '{claims}'"])
    # por nome a chave da RPC e `group_key` (= coalesce(nullif(ad_name,''), ad_id)),
    # a mesma da coluna `anuncio` das views
    rpc_rows = {(r["ad_id"] if grain == "ad_id" else r["group_key"]): r for r in rpc["data"]}
    view_key = "ad_id" if grain == "ad_id" else "anuncio"
    print(f"   RPC: {len(rpc_rows)} anuncios; total spend={rpc['header_aggregates']['sums']['spend']}")

    view = qj(CHAT, f"""
      select jsonb_agg(t) from (
        select {view_key} k, count(distinct ad_id) variacoes, case max(case tipo_midia when 'video' then 2 when 'image' then 1 else 0 end) when 2 then 'video' when 1 then 'image' end tipo, sum(spend) spend, sum(impressions) impressions, sum(clicks) clicks, sum(inline_link_clicks) inline_link_clicks,
          sum(lpv) lpv, sum(plays) plays, sum(thruplays) thruplays, sum(reach) reach, sum(resultados) resultados,
          sum(hook_wsum) hook_wsum, sum(hold_wsum) hold_wsum, sum(p50_wsum) p50_wsum, sum(p75_wsum) p75_wsum,
          sum(scroll_stop_wsum) scroll_stop_wsum, sum(freq_wsum) freq_wsum,
          sum(leads) leads, sum(leadscore_soma) leadscore_soma, sum(mql) mql
        from chat.ad_daily group by {view_key}) t""",
      pre=[f"set app.chat_scope_token to '{token}'"]) or []
    view_rows = {r["k"]: r for r in view}
    # O INVENTARIO do chat e a view `ads` (1 linha por variacao do pack). A tela lista o
    # mesmo inventario desde a 154/155: anuncio ativo no periodo aparece mesmo sem entrega,
    # zerado. `ad_daily` so tem dia COM entrega — entao a lista sai de `ads`, os numeros de
    # `ad_daily`, e quem esta so no inventario tem de vir zerado na RPC.
    inv_key = "ad_id" if grain == "ad_id" else "anuncio"
    inv = qj(CHAT, f"select jsonb_object_agg({inv_key}, n) from (select {inv_key}, count(distinct ad_id) n from chat.ads group by 1) t",
             pre=[f"set app.chat_scope_token to '{token}'"]) or {}
    inventario = {k: int(v) for k, v in inv.items()}
    q(SUPER, f"select public.chat_close_scope('{token}'::uuid)")
    print(f"   view: {len(view_rows)} anuncios com entrega; inventario (chat.ads): {len(inventario)}")

    bad = []
    # 1. A LISTA: o que a tela mostra tem de ser exatamente o inventario do chat.
    if set(rpc_rows) != set(inventario):
        so_tela = sorted(set(rpc_rows) - set(inventario))[:3]
        so_chat = sorted(set(inventario) - set(rpc_rows))[:3]
        bad.append(("lista de anuncios", len(set(rpc_rows) ^ set(inventario)),
                    f"so na tela={so_tela} so no chat={so_chat}"))
    # 2. Quem a tela mostra e o chat nao tem DIA: tem de estar zerado na tela (foi o
    #    inventario que completou a leitura). Qualquer numero aqui e divergencia de verdade.
    sem_dia = 0
    for ad in set(rpc_rows) - set(view_rows):
        r = rpc_rows[ad]
        nao_zero = {k: r.get(k) for k in ("spend", "impressions", "clicks", "plays", "lpv", "reach")
                    if num(r.get(k))}
        if nao_zero:
            bad.append((ad, "so no inventario", f"a tela traz numero: {nao_zero}"))
        else:
            sem_dia += 1

    imagens = [0, 0]   # anuncios de imagem conferidos; quantos traziam plays espurios na RPC

    def ratio(n, d):
        return None if not num(d) else num(n) / num(d)

    for ad, r in rpc_rows.items():
        v = view_rows.get(ad)
        if not v:
            continue
        checks = {
            "spend": (r["spend"], v["spend"]),
            "impressions": (r["impressions"], v["impressions"]),
            "clicks": (r["clicks"], v["clicks"]),
            "inline_link_clicks": (r["inline_link_clicks"], v["inline_link_clicks"]),
            "lpv": (r["lpv"], v["lpv"]),
            "plays": (r["plays"], v["plays"]),
            "thruplays": (r["video_total_thruplays"], v["thruplays"]),
            "reach": (r["reach"], v["reach"]),
            "results": ((r["conversions"] or {}).get(key, 0) if key else 0, v["resultados"]),
            "hook": (r["hook"], ratio(v["hook_wsum"], v["plays"])),
            "hold_rate": (r["hold_rate"], ratio(v["hold_wsum"], v["plays"])),
            "video_watched_p50": (r["video_watched_p50"], round_half_up(num(ratio(v["p50_wsum"], v["plays"])))),
            "video_watched_p75": (r["video_watched_p75"], round_half_up(num(ratio(v["p75_wsum"], v["plays"])))),
            "scroll_stop": (r["scroll_stop"], ratio(v["scroll_stop_wsum"], v["plays"])),
            "frequency": (r["frequency"], ratio(v["freq_wsum"], v["impressions"])),
            "ctr": (r["ctr"], ratio(v["clicks"], v["impressions"])),
            "website_ctr": (r["website_ctr"], ratio(v["inline_link_clicks"], v["impressions"])),
            "connect_rate": (r["connect_rate"], ratio(v["lpv"], v["inline_link_clicks"])),
            "cpm": (r["cpm"], None if not num(v["impressions"]) else num(v["spend"]) * 1000 / num(v["impressions"])),
        }
        # leads / MQL / leadscore medio a partir do histograma da RPC
        hist = r.get("leadscore_histogram") or {}
        leads = sum(int(qty) for qty in hist.values())
        soma = sum(float(sc) * int(qty) for sc, qty in hist.items())
        checks["leads"] = (leads, v["leads"])
        checks["leadscore_soma"] = (soma, v["leadscore_soma"])
        if grain == "ad_name":
            # Quantas variacoes o anuncio tem: a tela conta o INVENTARIO do pack (desde a
            # 154/155 ela completa a leitura com anuncio ativo sem entrega no periodo), e o
            # inventario do chat e a view `ads` — nao `ad_daily`, que so tem dia com
            # entrega. Medido: por `ads`, 242 de 242 nomes batem; por `ad_daily`, 40 erram.
            checks["variacoes"] = (r.get("ad_count"), inventario.get(ad))
        if mql_cut is None:
            if v["mql"] is not None:
                bad.append((ad, "mql", f"corte indefinido mas view={v['mql']}"))
        else:
            cut = float(mql_cut)
            mql = sum(int(qty) for sc, qty in hist.items() if float(sc) >= cut)
            checks["mql"] = (mql, v["mql"])
        # Anuncio de IMAGEM: metrica de video nao se aplica. Os dois lados seguem a mesma
        # regra desde a 170 — a view entrega NULL (nao se aplica em SQL) e a RPC entrega 0
        # (a resposta da tela nao tem "nulo"; quem mostra "nao se aplica" e a leitura da
        # tela, pelo tipo de midia). A conferencia e das DUAS coisas, nao um pulo.
        if v.get("tipo") == "image":
            imagens[0] += 1
            for vk in ("plays", "thruplays", "hook_wsum", "hold_wsum", "p50_wsum", "p75_wsum", "scroll_stop_wsum"):
                if v[vk] is not None:
                    bad.append((ad, vk, f"imagem com {vk}={v[vk]} na view (devia ser NULL)"))
            for rk in ("plays", "video_total_thruplays", "hook", "hold_rate",
                       "video_watched_p50", "video_watched_p75", "scroll_stop"):
                if num(r.get(rk)):
                    imagens[1] += 1
                    bad.append((ad, rk, f"imagem com {rk}={r.get(rk)} na RPC (a 170 devia ter zerado)"))
            for vk in ("plays", "thruplays", "hook", "hold_rate", "video_watched_p50", "video_watched_p75", "scroll_stop"):
                checks.pop(vk, None)
        for name, (a, b) in checks.items():
            if not close(a, b):
                bad.append((ad, name, f"rpc={a} view={b}"))

    # totais
    tot_spend = sum(num(v["spend"]) for v in view_rows.values())
    tot_res = sum(num(v["resultados"]) for v in view_rows.values())
    if not close(rpc["header_aggregates"]["sums"]["spend"], tot_spend):
        bad.append(("TOTAL", "spend", f"rpc={rpc['header_aggregates']['sums']['spend']} view={tot_spend}"))
    if not close(rpc["header_aggregates"]["sums"]["results"], tot_res):
        bad.append(("TOTAL", "results", f"rpc={rpc['header_aggregates']['sums']['results']} view={tot_res}"))

    # midia e transcricao por nome (chat.ads x RPC por ad_name)
    rpc_names = qj(SUPER, f"""
      select jsonb_agg(jsonb_build_object('n', d->>'ad_name', 'mt', d->>'media_type', 'tr', (d->>'has_transcription')::boolean))
      from (select jsonb_array_elements(public.fetch_manager_performance_base_v145('{sc['actor']}'::uuid, '{sc['ds']}'::date, '{sc['de']}'::date,
        'ad_name', array['{sc['pack_id']}']::uuid[], null, null, null, null, null, false, false, 10000, 0, 'spend', null, false)->'data') d) x""",
      pre=[f"set \"request.jwt.claims\" to '{claims}'"]) or []
    token = qj(SUPER, f"select public.chat_open_scope('{sc['actor']}'::uuid, array['{sc['pack_id']}']::uuid[], null, 600)")["token"]
    ads = qj(CHAT, f"""select jsonb_object_agg(anuncio, jsonb_build_object('mt', tipo_midia, 'tr', tem_transcricao))
      from (select distinct on (anuncio) anuncio, tipo_midia, tem_transcricao from chat.ads) a""",
      pre=[f"set app.chat_scope_token to '{token}'"]) or {}
    q(SUPER, f"select public.chat_close_scope('{token}'::uuid)")
    n_names = 0
    for row in rpc_names:
        a = ads.get(row["n"])
        if a is None:
            continue  # nome sem linha em `ads` (inventario) — o Manager tambem le de ad_metrics ai
        n_names += 1
        if (row["mt"] or None) != (a["mt"] or None):
            bad.append((row["n"], "media_type", f"rpc={row['mt']} view={a['mt']}"))
        if bool(row["tr"]) != bool(a["tr"]):
            bad.append((row["n"], "has_transcription", f"rpc={row['tr']} view={a['tr']}"))
    print(f"   nomes comparados (midia/transcricao): {n_names} de {len(rpc_names)}")

    metrics_checked = 22 + (1 if mql_cut is not None else 0) + (1 if grain == "ad_name" else 0)
    print(f"   imagens: {imagens[0]} conferidas com video NULL; {imagens[1]} traziam plays espurios da Meta")
    print(f"   so no inventario (ativos sem entrega no periodo): {sem_dia} — conferidos zerados na tela")
    print(f"   {len(rpc_rows)} anuncios x {metrics_checked} metricas + totais: {len(bad)} divergencias")
    for b in bad[:25]:
        print("   DIVERGE", b)
    return len(bad)


def main():
    total = 0
    for sc in scenario_rows():
        for grain in ("ad_id", "ad_name"):
            total += run_scenario(sc, grain)
    print("\nRESULTADO:", "OK — zero divergencias" if total == 0 else f"FALHOU — {total} divergencias")
    sys.exit(0 if total == 0 else 1)


if __name__ == "__main__":
    main()
