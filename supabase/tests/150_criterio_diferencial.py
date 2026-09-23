"""Diferencial do CRITERIO DE VALIDACAO: avaliador da tela x SQL do chat.

A tela decide quem pode ser julgado com `rowMatchesRules` (frontend/lib/rules/evaluate.ts)
sobre as linhas da RPC do Manager agrupadas por nome — a v155, a primeira COM o inventario
(variacao entregavel sem entrega no periodo). Ate 23/09 este teste usava a v145, anterior
ao inventario, e por isso dizia "zero divergencias" em status enquanto o chat contava 36
criativos ativos contra 42 da tela: os dois lados ignoravam a mesma coisa.

UNIVERSO COMPARADO: os criativos com entrega no periodo — os unicos que uma consulta do
chat sobre `ad_daily` (ranking, julgamento) consegue listar. O criativo que so existe no
inventario (nenhuma variacao entregou) aparece na tela com zeros; ele fica fora da
comparacao e o total e impresso. Perguntas sobre ELE ("ativos sem entrega") o modelo
responde por `ads`, nao pelo criterio. O chat traduz o mesmo criterio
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
  * o criterio salvo de verdade (impressions > 3000);
  * (2026-09-23) campos de DIMENSAO com valores tirados das proprias linhas: tags (os 6
    operadores), status (cada motivo, has_none, is_active/is_paused), pack, conta, nome
    do criativo/campanha/conjunto (os 7 operadores de texto, regex invalida), data de
    criacao (5 comparacoes + vazio), anuncios ativos, e misturas com metrica.
    `ad_id` fica FORA: na linha agregada a tela le o ID do representante e o chat le
    "alguma variacao" (desvio deliberado, ver criteria.py).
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
from datetime import date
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


def dimension_battery(rows: list[dict], names: dict) -> list[tuple[str, dict]]:
    """Casos de dimensao com valores que EXISTEM nas linhas (senao o teste so provaria
    que ninguem passa dos dois lados)."""
    out: list[tuple[str, dict]] = []
    tag_count: dict[str, int] = {}
    for r in rows:
        for t in r.get("tags") or []:
            tag_count[t["id"]] = tag_count.get(t["id"], 0) + 1
    tags = sorted(tag_count, key=lambda k: -tag_count[k])[:3]
    if tags:
        for op in ("has_any", "has_all", "has_none", "has_exact"):
            out.append((f"tags {op} 1", tree(cond("tags", op, tags[:1]))))
            if len(tags) > 1:
                out.append((f"tags {op} 2", tree(cond("tags", op, tags[:2]))))
    for op in ("is_empty", "is_not_empty", "operador_estranho"):
        out.append((f"tags {op}", tree(cond("tags", op, tags[:1]))))
    out.append(("tags sem valor", tree(cond("tags", "has_any", []))))

    for st in ("ACTIVE", "PAUSED", "ADSET_PAUSED", "CAMPAIGN_PAUSED", "ARCHIVED"):
        out.append((f"status {st}", tree(cond("status", "has_any", [st]))))
    out += [("status ativo ou pausado conj", tree(cond("status", "has_any", ["ACTIVE", "ADSET_PAUSED"]))),
            ("status has_none ativo", tree(cond("status", "has_none", ["ACTIVE"]))),
            ("status has_none pausas", tree(cond("status", "has_none", ["PAUSED", "CAMPAIGN_PAUSED"]))),
            ("status is_active", tree(cond("status", "is_active", None))),
            ("status is_paused", tree(cond("status", "is_paused", None))),
            ("status minusculo", tree(cond("status", "has_any", ["active"])))]

    packs = sorted({p for r in rows for p in (r.get("pack_ids") or [])})
    accs = sorted({a for r in rows for a in (r.get("account_ids") or [])})
    for field, vals in (("pack_ids", packs), ("account_ids", accs)):
        if vals:
            out.append((f"{field} tem", tree(cond(field, "has_any", vals[:1]))))
            out.append((f"{field} has_none", tree(cond(field, "has_none", vals[:1]))))
        out.append((f"{field} inexistente", tree(cond(field, "has_any", ["nao-existe"]))))

    def piece(text: str) -> str:
        text = (text or "").strip()
        return text[len(text) // 3: len(text) // 3 + 4] if len(text) >= 6 else text
    samples = {
        "ad_name": [r.get("group_key") or "" for r in rows],
        "campaign_name": list((names.get("campaigns") or {}).values()),
        "adset_name": list((names.get("adsets") or {}).values()),
    }
    for field, vals in samples.items():
        vals = [v for v in vals if v]
        if not vals:
            continue
        full, frag = vals[len(vals) // 2], piece(vals[0])
        for op, target in (("contains", frag), ("not_contains", frag), ("starts_with", full[:5]),
                           ("ends_with", full[-4:]), ("equals", full), ("not_equals", full),
                           ("equals", full.upper()), ("matches_regex", "^" + frag[:2]),
                           ("matches_regex", "([invalida"), ("is_empty", None), ("is_not_empty", None),
                           ("contains", "")):
            out.append((f"{field} {op} {target!r}", tree(cond(field, op, target))))

    dates = sorted({str(r["meta_created_time"])[:10] for r in rows if r.get("meta_created_time")})
    if dates:
        mid = dates[len(dates) // 2]
        for op in (">", "<", ">=", "<=", "="):
            out.append((f"criado {op} {mid}", tree(cond("meta_created_time", op, mid))))
    for op in ("is_empty", "is_not_empty"):
        out.append((f"criado {op}", tree(cond("meta_created_time", op, None))))

    for op, v in ((">", 0), (">=", 2), ("=", 1), ("<", 1)):
        out.append((f"ativos {op} {v}", tree(cond("active_count", op, v))))

    out += [
        ("mistura: impressoes e ativo", tree(cond("impressions", ">", 3000), cond("status", "has_any", ["ACTIVE"]))),
        ("mistura: OU tag ou gasto", tree(cond("tags", "has_any", tags[:1]), cond("spend", ">", 500), logic="OR")),
        ("OU entre dimensoes: ativo ou tag", tree(cond("status", "has_any", ["ACTIVE"]), cond("tags", "has_any", tags[:1]), logic="OR")),
        ("E entre dimensoes com negativa", tree(cond("status", "has_none", ["ACTIVE"]), cond("adset_name", "not_contains", "zzz"),
                                                 cond("active_count", "<", 1))),
        ("mistura: grupo com nome e data", tree(cond("ctr", ">", 1), {"type": "group", "logic": "OR", "conditions": [
            cond("status", "has_none", ["ACTIVE"]), cond("meta_created_time", ">=", dates[len(dates) // 2] if dates else "2026-01-01")]})),
    ]
    return out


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
        # a tela recebe o timestamptz serializado pelo PostgREST, em UTC; a sessao do lab
        # tem o fuso da maquina e mudaria o dia da data de criacao perto da meia-noite
        sup.execute("set timezone = 'UTC'")
        opened = sup.execute("select public.chat_open_scope(%s, array[%s]::uuid[], %s, 900) s",
                             (sc["actor"], sc["pack_id"], ev)).fetchone()["s"]
        sup.execute("select set_config('request.jwt.claims', %s, false)",
                    (json.dumps({"sub": sc["actor"], "role": "authenticated"}),))
        rpc = sup.execute(
            "select public.fetch_manager_performance_base_v155(%s::uuid, %s::date, %s::date, 'ad_name', array[%s]::uuid[],"
            " null, null, null, null, %s, true, false, 10000, 0, 'spend', null, false) r",
            (sc["actor"], sc["ds"], sc["de"], sc["pack_id"], ev)).fetchone()["r"]
    token, action_key = opened["token"], opened["action_key"]
    OPENED.append(token)
    mql_cut = None if opened["mql_cut"] is None else float(opened["mql_cut"])
    rows = rpc["data"]
    print(f"   RPC: {len(rows)} anuncios; acao={action_key}; corte MQL={mql_cut}")

    bad = 0
    with psycopg.connect(CHAT, row_factory=dict_row, autocommit=True) as chat:
        cases = battery(chat, token, has_event=action_key is not None) + dimension_battery(rows, rpc.get("names") or {})
        with tempfile.TemporaryDirectory() as tmp:
            ent, sai = Path(tmp) / "in.json", Path(tmp) / "out.json"
            ent.write_text(json.dumps({"rows": rows, "criteria": [{"name": n, "tree": t} for n, t in cases],
                                       "context": {"actionType": action_key, "mqlLeadscoreMin": mql_cut,
                                                   "names": rpc.get("names") or {}}}), encoding="utf-8")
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
        period = (date.fromisoformat(str(sc["ds"])[:10]), date.fromisoformat(str(sc["de"])[:10]))
        entregaram = {r["anuncio"] for r in chat.execute(
            "select distinct anuncio from ad_daily where dia between %s and %s", period).fetchall()}
        so_inventario = {r["group_key"] for r in rows} - entregaram
        print(f"   {len(so_inventario)} criativo(s) so de inventario (sem entrega) fora da comparacao")
        compared = 0
        for name, t in cases:
            compiled = compile_criteria(t, has_event=action_key is not None, period=period)
            tela_set = set(tela["result"][name]) & entregaram
            if compiled.status == "none":
                sql_set = entregaram                        # sem criterio: todo mundo passa
            elif compiled.status == "ok":
                sql = (f"select anuncio from ad_daily where dia between '{sc['ds']}' and '{sc['de']}' "
                       f"group by anuncio having {compiled.sql}")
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
