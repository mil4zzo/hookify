# -*- coding: utf-8 -*-
"""Uma pergunta inteira pelo Chat Analista, contra os dados REAIS do laboratorio.

Exercita o caminho completo — rota -> freios -> lease -> escopo (chat_open_scope)
-> prompt com os nomes dos packs -> loop -> sandbox como `chat_readonly` -> views
-> ferramentas -> desfecho gravado -> polling — sem tocar producao e, no modo
padrao, sem gastar um centavo de API (modelo roteirizado que emite SQL de verdade).

    # o que da para analisar no laboratorio
    python scripts/chat_smoke.py --list

    # de graca: modelo falso, consultas reais
    python scripts/chat_smoke.py

    # de verdade: precisa de ANTHROPIC_API_KEY preenchida em backend/.env (custa ~US$0,10-1,00)
    python scripts/chat_smoke.py --real --ask "Quais 3 anuncios tem o pior CPR?"

Sem `--pack`, escolhe sozinho o pack com mais dados do lab e o periodo dele.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# A resposta do modelo traz ≥, —, acentos. Com a saida em pipe o Windows usa cp1252
# e o print quebrava DEPOIS de a pergunta ter sido paga. Nunca quebrar por isso.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# ANTES de importar o app: liga o chat e aponta o sandbox para o laboratorio.
os.environ["CHAT_ENABLED"] = "true"
from scripts.chat_local_lab import assert_sandbox_is_lab, install, list_lab_packs  # noqa: E402

assert_sandbox_is_lab()

from fastapi.testclient import TestClient  # noqa: E402

import app.main as main  # noqa: E402
from app.core.auth import get_current_user  # noqa: E402
from app.routes import chat as chat_routes  # noqa: E402
from app.services.chat.llm_client import LLMReply, LLMUsage, ToolUse  # noqa: E402


# ---------------------------------------------------------------------------
# Modelo roteirizado: emite SQL de verdade e usa as 3 ferramentas, sem rede
# ---------------------------------------------------------------------------
class ScriptedLLM:
    """Encena o que um analista faria: agrega, olha a copy, le a transcricao,
    responde. As consultas sao reais — quem responde e o Postgres."""

    def __init__(self, question: str):
        self.question = question
        self.turn = 0

    @staticmethod
    def _last_tool_json(messages: list[dict]) -> dict:
        for m in reversed(messages):
            for b in m.get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    raw = str(b.get("content") or "")
                    raw = raw[raw.find("{") :] if "{" in raw else "{}"
                    try:
                        return json.loads(raw)
                    except json.JSONDecodeError:
                        return {}
        return {}

    async def complete(self, *, system, tools, messages, max_tokens, tool_choice=None):
        self.turn += 1
        usage = LLMUsage(input_tokens=1200, output_tokens=90, cache_read_input_tokens=8000)

        if tool_choice is not None:  # volta final forcada
            return LLMReply("end_turn", ["Resposta final forcada pelo teto."], [], usage,
                            [{"type": "text", "text": "Resposta final forcada pelo teto."}])

        if self.turn == 1:
            sql = (
                "select anuncio, count(distinct ad_id) as variacoes, sum(spend) as gasto, "
                "sum(impressions) as impressoes, sum(resultados) as resultados, "
                "case when sum(resultados) > 0 then sum(spend) / sum(resultados) end as cpr "
                "from ad_daily group by anuncio order by gasto desc limit 5"
            )
            return self._tool("run_query", {"sql": sql, "purpose": "gasto, resultados e CPR dos 5 maiores anuncios"}, usage,
                              text="Vou olhar os maiores gastos.")

        if self.turn == 2:
            rows = self._last_tool_json(messages).get("rows") or []
            nomes = [str(r.get("anuncio")) for r in rows if r.get("anuncio")][:3]
            self._nomes = nomes
            return self._tool("get_creatives", {"anuncios": nomes}, usage, text="Agora o que esses anuncios dizem.")

        if self.turn == 3:
            return self._tool("get_transcripts", {"anuncios": getattr(self, "_nomes", [])[:2]}, usage,
                              text="E a transcricao dos videos.")

        texto = (
            "**Resumo do teste local.** As tres ferramentas rodaram contra os dados do laboratorio: "
            "agreguei gasto/CPR por anuncio, li copy e headline dos maiores e busquei a transcricao. "
            "Este texto e do modelo falso — no modo `--real` quem escreve e o Opus."
        )
        return LLMReply("end_turn", [texto], [], usage, [{"type": "text", "text": texto}])

    @staticmethod
    def _tool(name: str, inp: dict, usage: LLMUsage, text: str = "") -> LLMReply:
        tid = f"tu_{name}"
        content: list[dict] = ([{"type": "text", "text": text}] if text else []) + [
            {"type": "tool_use", "id": tid, "name": name, "input": inp}
        ]
        return LLMReply("tool_use", [text] if text else [], [ToolUse(tid, name, inp)], usage, content)


# ---------------------------------------------------------------------------
def main_cli() -> int:
    ap = argparse.ArgumentParser(description="Uma pergunta do chat contra o laboratorio")
    ap.add_argument("--list", action="store_true", help="lista os packs com dado no laboratorio e sai")
    ap.add_argument("--user", help="user_id (default: o dono do pack escolhido)")
    ap.add_argument("--pack", action="append", help="pack_id (repetivel; default: o maior do lab)")
    ap.add_argument("--event", help="evento de conversao (default: o 1o do pack)")
    ap.add_argument("--from", dest="dfrom", help="inicio do periodo (default: date_start do pack)")
    ap.add_argument("--to", dest="dto", help="fim do periodo (default: date_stop do pack)")
    ap.add_argument("--ask", default="Quais anuncios gastaram mais e qual o CPR deles?", help="a pergunta")
    ap.add_argument("--real", action="store_true", help="usa a API da Anthropic (custa dinheiro)")
    ap.add_argument("--timeout", type=int, default=240, help="segundos de polling")
    args = ap.parse_args()

    if args.list:
        rows = list_lab_packs(args.user, limit=15)
        if not rows:
            print("Nenhum pack com dado no rollup do laboratorio.")
            return 1
        print(f"{'pack_id':38} {'linhas':>8} {'gasto':>12}  {'periodo':23} nome")
        for r in rows:
            print(f"{r['pack_id']:38} {r['linhas']:>8} {float(r['gasto']):>12,.0f}  "
                  f"{r['date_start']} a {r['date_stop']}  {r['name']}  [{r['evento']}]")
        print("\nDica: o user_id do 1o e", rows[0]["user_id"])
        return 0

    packs = [p for p in (args.pack or []) if p]
    if not packs:
        found = list_lab_packs(args.user, limit=1)
        if not found:
            print("Laboratorio sem pack com dado. Rode --list.")
            return 1
        top = found[0]
        packs = [top["pack_id"]]
        args.user = args.user or top["user_id"]
        args.event = args.event or (top["evento"] or None)
        args.dfrom = args.dfrom or str(top["date_start"])
        args.dto = args.dto or str(top["date_stop"])
        print(f"Escolhi sozinho: {top['name']} ({top['linhas']} linhas, {args.dfrom} a {args.dto})")
    if not args.user or not args.dfrom or not args.dto:
        print("Com --pack explicito, informe tambem --user, --from e --to.")
        return 1

    if args.real:
        from app.core import config as _cfg

        needed = "OPENAI_API_KEY" if _cfg.CHAT_PROVIDER.startswith("openai") else "ANTHROPIC_API_KEY"
        if not os.environ.get(needed):
            print(f"--real exige a chave: preencha {needed}= em backend/.env.")
            return 1

    store, sb = install(chat_routes)
    scripted = ScriptedLLM(args.ask)
    if args.real:
        from app.core import config as _cfg
        from app.services.chat.llm_client import build_llm_client

        chat_routes.get_llm = build_llm_client
        modelo = _cfg.CHAT_OPENAI_MODEL if _cfg.CHAT_PROVIDER.startswith("openai") else _cfg.CHAT_MODEL
        print(f"MODO REAL: chamando {_cfg.CHAT_PROVIDER} / {modelo} (isto custa dinheiro).")
    else:
        chat_routes.get_llm = lambda: scripted
        print("MODO FALSO: modelo roteirizado, consultas reais, custo zero.")

    main.app.dependency_overrides[get_current_user] = lambda: {"user_id": args.user, "token": "local"}
    t0 = time.perf_counter()
    try:
        with TestClient(main.app) as client:
            st = client.get("/chat/status")
            print(f"\n/chat/status -> {st.status_code} {st.json()}")

            body = {"pack_ids": packs, "action_type": args.event, "focus_date_start": args.dfrom, "focus_date_stop": args.dto}
            r = client.post("/chat/conversations", json=body)
            if r.status_code != 201:
                print(f"FALHOU ao criar a conversa: {r.status_code} {r.text}")
                return 1
            conv = r.json()
            cid = conv["conversation"]["id"]
            print(f"conversa {cid} · packs: {', '.join(p['name'] for p in conv['packs'])}")

            r = client.post(f"/chat/conversations/{cid}/messages", json={"text": args.ask})
            if r.status_code != 202:
                print(f"FALHOU ao enviar: {r.status_code} {r.text}")
                return 1
            sent = r.json()
            mid = sent["assistant_message"]["id"]
            print(f"202 aceito · cota {sent['quota']['used']}/{sent['quota']['quota']} · pergunta: {args.ask!r}\n")

            seen = 0
            deadline = time.time() + args.timeout
            msg = sent["assistant_message"]
            while time.time() < deadline:
                time.sleep(1.0)
                pr = client.get(f"/chat/conversations/{cid}/messages/{mid}")
                if pr.status_code != 200:
                    print(f"FALHOU no polling: {pr.status_code} {pr.text}")
                    return 1
                msg = pr.json()["message"]
                for p in msg["progress"][seen:]:
                    extra = f"erro: {p['error']}" if p.get("error") else f"{p.get('rows', '-')} linhas · {p['ms']} ms"
                    print(f"  [{p['step']}] {p['tool']}: {p['purpose']} — {extra}")
                seen = len(msg["progress"])
                if msg["status"] != "pending":
                    break

            print(f"\nstatus: {msg['status']}" + (f" ({msg['failure_reason']})" if msg.get("failure_reason") else ""))
            print("-" * 70)
            print(msg["content"] or "(sem texto)")
            print("-" * 70)
            u = msg.get("usage") or {}
            if u:
                print(f"uso: {u.get('calls')} chamadas · entrada {u.get('input_tokens')} "
                      f"(cache {u.get('cache_read_input_tokens')}) · saida {u.get('output_tokens')} "
                      f"· US$ {u.get('cost_usd')} · {u.get('duration_ms')} ms")
            hist = client.get(f"/chat/conversations/{cid}/messages").json()
            print(f"historico: {len(hist['messages'])} linha(s) · titulo: {hist['conversation']['title']!r}")
            lease = store.get_lease(args.user)
            token_rows = store.db.scalar("select count(*) from chat.query_scopes")
            print(f"faxina: lease {'SOLTO' if lease is None else 'PRESO ' + str(lease)} · escopos abertos: {token_rows}")
            ok = msg["status"] in ("complete", "partial") and lease is None
            print(f"\n{'OK' if ok else 'ATENCAO'} — {time.perf_counter() - t0:.1f}s")
            return 0 if ok else 1
    finally:
        main.app.dependency_overrides.pop(get_current_user, None)


if __name__ == "__main__":
    raise SystemExit(main_cli())
