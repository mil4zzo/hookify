"""Diferencial do CRITERIO DE VALIDACAO: avaliador da tela x SQL do chat.

A tela decide quem pode ser julgado com `rowMatchesRules` (frontend/lib/rules/evaluate.ts)
sobre as linhas da RPC do Manager agrupadas por nome. O chat traduz o mesmo criterio
para SQL (backend/app/services/chat/criteria.py) e aplica em `having`. Este script roda
OS DOIS sobre os mesmos anuncios e compara quem passa — o avaliador da tela de verdade,
via tsx, nao uma copia dele.

Bateria, por cenario (pack proprio; pack compartilhado lido pelo convidado):
  * cada metrica do dicionario x > < >= <= != (alvo ENTRE dois valores reais, para nao
    medir ruido de ponto flutuante na fronteira), = (alvo igual a um valor real),
    is_empty e is_not_empty;
  * estrutura: OU, grupo aninhado, subgrupo vazio, campo desconhecido, valor texto,
    valor em branco (vira 0), virgula decimal, valor que nao e numero, operador
    desconhecido;
  * o criterio salvo de verdade (impressions > 3000).
E confere que a escala de porcentagem do registro da tela (`isRatioPercent`) e a do
dicionario do chat (`ratio`) sao a mesma.

Uso (laboratorio; recusa Supabase):  python supabase/tests/150_criterio_diferencial.py
Exige: 150 aplicada no lab, chat_readonly com senha lab_chat, frontend com node_modules.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.services.chat.criteria import compile_criteria, metric_specs  # noqa: E402

SUPER = os.environ.get("LAB_DSN", "postgresql://hookify_lab:lab_hookify_2026@127.0.0.1:5432/hookify_lab")
CHAT = os.environ.get("CHAT_LAB_DSN", "postgresql://chat_readonly:lab_chat@127.0.0.1:5432/hookify_lab")
if "supabase" in SUPER or "supabase" in CHAT:
    sys.exit("recusado: isto roda no laboratorio, nunca em producao")

# cenarios: os mesmos do diferencial das views
_spec = importlib.util.spec_from_file_location("dif150", Path(__file__).with_name("150_diferencial.py"))
_dif = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_dif)

# tokens abertos: fechados no fim mesmo se uma rodada cair no meio (senao ficam ate o TTL)
OPENED: list[str] = []


def cond(field, op, value, id_="c"):
    return {"id": id_, "type": "condition", "field": field, "operator": op, "value": value}


def tree(*nodes, logic="AND"):
    return {"logic": logic, "conditions": list(nodes)}


def battery(chat, token: str, has_event: bool) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = [("salvo: impressions > 3000", tree(cond("impressions", ">", 3000)))]
    with chat.cursor() as cur:
        cur.execute("select set_config('app.chat_scope_token', %s, false)", (token,))
        for key, spec in sorted(metric_specs().items()):
            expr = "NULL::numeric" if key in ("results", "cpr", "page_conv") and not has_event else spec.formula
            cur.execute(f"select distinct v::float8 v from (select ({expr}) v from ad_daily group by anuncio) x "
                        "where v is not null order by 1")
            values = [r["v"] for r in cur.fetchall()]
            scale = 100.0 if spec.ratio else 1.0
            for op in ("is_empty", "is_not_empty"):
                out.append((f"{key} {op}", tree(cond(key, op, None))))
            if len(values) >= 2:
                k = len(values) // 2
                between = (values[k - 1] + values[k]) / 2 * scale
                for op in (">", "<", ">=", "<=", "!="):
                    out.append((f"{key} {op} {between:.6g}", tree(cond(key, op, between))))
                out.append((f"{key} = {values[k] * scale:.6g}", tree(cond(key, "=", values[k] * scale))))
    out += [
        ("OU: impressions alto ou hook >= 30%", tree(cond("impressions", ">", 300000), cond("hook", ">=", 30), logic="OR")),
        ("grupo aninhado", tree(cond("spend", ">", 500),
                                {"type": "group", "logic": "OR", "conditions": [cond("ctr", ">", 1), cond("plays", "<", 1000)]})),
        ("subgrupo vazio", tree(cond("impressions", ">", 3000), {"type": "group", "logic": "OR", "conditions": []})),
        ("campo desconhecido e ignorado", tree(cond("nao_existe", ">", 1), cond("impressions", ">", 3000))),
        ("valor texto", tree(cond("impressions", ">", "3000"))),
        ("valor em branco vira 0", tree(cond("spend", ">", ""))),
        ("virgula decimal", tree(cond("ctr", ">", "0,8"))),
        ("valor que nao e numero", tree(cond("impressions", ">", "abc"), cond("spend", ">", 100))),
        ("operador desconhecido", tree(cond("hook", "~", 10))),
        ("raiz OU com grupo E", tree({"type": "group", "logic": "AND", "conditions": [cond("hook", ">", 40), cond("plays", ">=", 1000)]},
                                     cond("cpr", "<", 20), logic="OR")),
    ]
    return out


def run_scenario(sc, npx: str) -> int:
    print(f"\n== {sc['label']}: {sc['name']} ({sc['ds']}..{sc['de']}, evento={sc['event']})")
    ev = sc["event"] or None
    with psycopg.connect(SUPER, row_factory=dict_row, autocommit=True) as sup:
        opened = sup.execute("select public.chat_open_scope(%s, array[%s]::uuid[], %s, 900) s",
                             (sc["actor"], sc["pack_id"], ev)).fetchone()["s"]
        sup.execute("select set_config('request.jwt.claims', %s, false)",
                    (json.dumps({"sub": sc["actor"], "role": "authenticated"}),))
        rpc = sup.execute(
            "select public.fetch_manager_performance_base_v145(%s::uuid, %s::date, %s::date, 'ad_name', array[%s]::uuid[],"
            " null, null, null, null, %s, true, false, 10000, 0, 'spend', null, false) r",
            (sc["actor"], sc["ds"], sc["de"], sc["pack_id"], ev)).fetchone()["r"]
    token, action_key = opened["token"], opened["action_key"]
    OPENED.append(token)
    mql_cut = None if opened["mql_cut"] is None else float(opened["mql_cut"])
    rows = rpc["data"]
    print(f"   RPC: {len(rows)} anuncios; acao={action_key}; corte MQL={mql_cut}")

    bad = 0
    with psycopg.connect(CHAT, row_factory=dict_row, autocommit=True) as chat:
        cases = battery(chat, token, has_event=action_key is not None)
        with tempfile.TemporaryDirectory() as tmp:
            ent, sai = Path(tmp) / "in.json", Path(tmp) / "out.json"
            ent.write_text(json.dumps({"rows": rows, "criteria": [{"name": n, "tree": t} for n, t in cases],
                                       "context": {"actionType": action_key, "mqlLeadscoreMin": mql_cut}}), encoding="utf-8")
            r = subprocess.run([npx, "tsx", "scripts/criteria-eval.ts", str(ent), str(sai)],
                               cwd=ROOT / "frontend", capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode != 0:
                raise RuntimeError("avaliador da tela falhou:\n" + r.stderr[-2000:])
            tela = json.loads(sai.read_text(encoding="utf-8"))

        # escala de porcentagem: registro da tela x dicionario
        specs = metric_specs()
        for f in tela["registry"]:
            if f["kind"] == "metric" and f["id"] in specs and f["ratio"] != specs[f["id"]].ratio:
                bad += 1
                print(f"   DIVERGE escala de {f['id']}: tela ratio={f['ratio']} dicionario ratio={specs[f['id']].ratio}")

        chat.execute("select set_config('app.chat_scope_token', %s, false)", (token,))
        compared = 0
        for name, t in cases:
            compiled = compile_criteria(t, has_event=action_key is not None)
            tela_set = set(tela["result"][name])
            if compiled.status == "none":
                sql_set = {r["group_key"] for r in rows}   # sem criterio: todo mundo passa
            elif compiled.status == "ok":
                sql = f"select anuncio from ad_daily group by anuncio having {compiled.sql}"
                t0 = time.perf_counter()
                try:
                    sql_set = {r["anuncio"] for r in chat.execute(sql).fetchall()}
                except psycopg.errors.QueryCanceled:
                    bad += 1
                    print(f"   TIMEOUT [{name}] {time.perf_counter() - t0:.1f}s")
                    print("      " + sql[:400])
                    continue
                if time.perf_counter() - t0 > 2:
                    print(f"   LENTO [{name}] {time.perf_counter() - t0:.1f}s")
            else:
                print(f"   ? {name}: status {compiled.status}")
                continue
            compared += 1
            if tela_set != sql_set:
                bad += 1
                so_tela, so_sql = sorted(tela_set - sql_set)[:3], sorted(sql_set - tela_set)[:3]
                print(f"   DIVERGE [{name}] tela={len(tela_set)} sql={len(sql_set)}  so na tela={so_tela}  so no sql={so_sql}")
        print(f"   {compared} criterios comparados sobre {len(rows)} anuncios: {bad} divergencias")
    with psycopg.connect(SUPER, autocommit=True) as sup:
        sup.execute("select public.chat_close_scope(%s::uuid)", (token,))
    return bad


def main():
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if not npx:
        sys.exit("npx nao encontrado (precisa do node para rodar o avaliador da tela)")
    try:
        total = sum(run_scenario(sc, npx) for sc in _dif.scenario_rows())
    finally:
        with psycopg.connect(SUPER, autocommit=True) as sup:
            for tok in OPENED:
                sup.execute("select public.chat_close_scope(%s::uuid)", (tok,))
    print("\nRESULTADO:", "OK — zero divergencias" if total == 0 else f"FALHOU — {total} divergencias")
    sys.exit(0 if total == 0 else 1)


if __name__ == "__main__":
    main()
