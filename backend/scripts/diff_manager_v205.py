#!/usr/bin/env python
"""
Teste DIFERENCIAL da migration 205 (atualização cirúrgica de status).

Dois contratos, nos cenários do diferencial da 161/170:

  C1. `fetch_manager_rankings_v205` SEM `p_touched_ids` devolve, byte a byte, a resposta
      da v201 — a tela inteira não muda nada.
  C2. COM `p_touched_ids` (anúncios representantes de algumas linhas e, nas abas de
      conjunto/campanha, o próprio id de uma linha), a resposta traz:
        - toda linha que contém um anúncio tocado (nenhuma faltando);
        - cada linha IDÊNTICA à mesma linha da v201 inteira — status, contagens,
          métricas, nomes, miniatura. Só a posição (`row_order`) pode mudar: ela é
          relativa às linhas devolvidas;
        - nenhuma linha que não contenha um anúncio tocado.

    py backend/scripts/diff_manager_v205.py                 # laboratório
    py backend/scripts/diff_manager_v205.py --filter ad_name --verbose
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(AQUI.parent))

import diff_manager_v161 as D  # noqa: E402
import diff_rankings_rollup as R  # noqa: E402
from app.routes import analytics as A  # noqa: E402
from app.services.manager_columns import as_row_payload  # noqa: E402
from app.services.thumbnail_cache import DEFAULT_BUCKET, public_storage_prefix  # noqa: E402

SEP = D.SEP
OLD = "public.fetch_manager_rankings_v201"
NEW = "public.fetch_manager_rankings_v205"
POSICAO = {"row_order", "rank"}
AMOSTRA = 6


def linhas(texto: str) -> list[dict]:
    return A._normalize_rankings_rpc_response(as_row_payload(json.loads(texto))).get("data") or []


def chave(r: dict) -> str:
    return r.get("group_key") or r.get("ad_id")


def bloco(s: dict, extra: str, fn: str) -> str:
    agg = "select coalesce(json_agg(v), '[]')::text from {call} v"
    return "(" + agg.format(call=R.call_sql(fn, s, extra)) + ")"


def sql_inteiro(s: dict, prefixo: str | None) -> str:
    extra = ", " + ("true" if s.get("include_custom") else "false") + ", " + R.q(prefixo)
    claims = json.dumps({"sub": s["actor"], "role": "authenticated"})
    return "\n".join([
        "begin transaction isolation level repeatable read read only;",
        "set local statement_timeout = 0;",
        f"set local request.jwt.claims = {R.q(claims)};",
        "select " + bloco(s, extra, OLD) + f" || {R.q(SEP)} || " + bloco(s, extra + ", null::date[], null::text[]", NEW) + ";",
        "rollback;",
    ])


def sql_tocado(s: dict, prefixo: str | None, tocados: list[str]) -> str:
    # Como o navegador pede: página inteira (offset 0, teto 100 mil), o resto igual.
    s2 = dict(s, offset=0, limit=100000)
    arr = "array[" + ", ".join(R.q(t) for t in tocados) + "]::text[]"
    extra = ", " + ("true" if s.get("include_custom") else "false") + ", " + R.q(prefixo) + ", null::date[], " + arr
    claims = json.dumps({"sub": s["actor"], "role": "authenticated"})
    return "\n".join([
        "begin transaction isolation level repeatable read read only;",
        "set local statement_timeout = 0;",
        f"set local request.jwt.claims = {R.q(claims)};",
        "select " + bloco(s2, extra, NEW) + ";",
        "rollback;",
    ])


def membros_sql(s: dict, tocados: list[str]) -> str:
    """Grupos que DEVEM voltar: os de cada anúncio tocado na v201 inteira (por anúncio)."""
    s2 = dict(s, group_by="ad_id", offset=0, limit=100000, order_by="spend")
    extra = ", false, null"
    claims = json.dumps({"sub": s["actor"], "role": "authenticated"})
    return "\n".join([
        "begin transaction isolation level repeatable read read only;",
        "set local statement_timeout = 0;",
        f"set local request.jwt.claims = {R.q(claims)};",
        "select " + bloco(s2, extra, OLD) + ";",
        "rollback;",
    ])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("DIFF_URL", D.LAB))
    ap.add_argument("--filter", default=None)
    ap.add_argument("--only", default=None)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--seed", type=int, default=205)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    psql = R.find_psql()
    prefixo = public_storage_prefix(DEFAULT_BUCKET) or "https://exemplo.supabase.co/storage/v1/object/public/ad-thumbs/"
    meta = R.discover(psql, args.url)
    campanhas = json.loads(R.run_sql(psql, args.url, D.CAMPANHAS_SQL).strip())
    scen = D.cenarios(meta, campanhas)
    if args.filter:
        scen = [s for s in scen if args.filter in s["id"]]
    if args.only:
        scen = [s for s in scen if s["actor"].startswith(args.only)]
    print(f"{len(scen)} cenários", flush=True)

    def rodar(s: dict):
        fora: list[str] = []
        out = R.run_sql(psql, args.url, sql_inteiro(s, prefixo)).strip()
        antes, depois = out.split(SEP)
        if antes != depois:
            fora.append(f"C1: v205 sem lista difere da v201 ({len(antes)} x {len(depois)} bytes)")
        inteiro = linhas(antes)
        if not inteiro:
            return s["id"], 0, 0, fora
        rnd = random.Random(f"{args.seed}|{s['id']}")
        amostra = rnd.sample(inteiro, min(AMOSTRA, len(inteiro)))
        tocados = sorted({str(r["ad_id"]) for r in amostra if r.get("ad_id")})
        g = (s.get("group_by") or "").strip()
        if g in ("adset_id", "campaign_id"):
            tocados.append(chave(amostra[0]))          # o próprio conjunto/campanha mudou

        # Linhas esperadas: as que contêm algum anúncio tocado. Chave do anúncio no grão
        # da aba, lida da v201 por anúncio no mesmo período e packs.
        por_anuncio = linhas(R.run_sql(psql, args.url, membros_sql(s, tocados)).strip())
        campo = {"ad_id": "ad_id", "ad_name": "ad_name", "adset_id": "adset_id", "campaign_id": "campaign_id"}[g]
        esperadas = {str(r.get(campo) or r.get("ad_id")) for r in por_anuncio if str(r.get("ad_id")) in tocados}
        if g in ("adset_id", "campaign_id"):
            esperadas.add(chave(amostra[0]))

        cirurgica = linhas(R.run_sql(psql, args.url, sql_tocado(s, prefixo, tocados)).strip())
        por_chave = {chave(r): r for r in inteiro}
        voltaram = {chave(r) for r in cirurgica}
        # Só cobra o que a página da v201 mostrou: com offset/limit, a linha pode existir fora dela.
        faltando = {k for k in esperadas if k in por_chave} - voltaram
        if faltando:
            fora.append(f"C2: faltaram {len(faltando)} linhas tocadas: {sorted(map(str, faltando))[:3]}")
        sobrando = voltaram - esperadas
        if sobrando:
            fora.append(f"C2: vieram {len(sobrando)} linhas sem anúncio tocado: {sorted(map(str, sobrando))[:3]}")
        for r in cirurgica:
            k = chave(r)
            x = por_chave.get(k)
            if x is None:
                continue
            for c in sorted((set(x) | set(r)) - POSICAO):
                if x.get(c) != r.get(c):
                    fora.append(f"C2: {k}.{c}: inteira={str(x.get(c))[:60]!r} cirurgica={str(r.get(c))[:60]!r}")
            if len(fora) > 12:
                fora.append("... (cortado)")
                break
        return s["id"], len(inteiro), len(cirurgica), fora

    falhas = total_inteiro = total_cir = 0
    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for sid, n, m, fora in ex.map(rodar, scen):
            total_inteiro += n
            total_cir += m
            if fora:
                falhas += 1
                print(f"DIVERGE {sid} ({n} linhas, {m} cirurgicas)")
                for d in fora:
                    print("   ", d)
            elif args.verbose:
                print(f"ok      {sid} ({n} linhas, {m} cirurgicas)")

    print(f"\n{len(scen)} cenários, {total_inteiro} linhas inteiras, {total_cir} linhas cirúrgicas comparadas, {falhas} fora do contrato")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
