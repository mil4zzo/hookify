# -*- coding: utf-8 -*-
"""Backend local com o Chat Analista ligado no LABORATORIO — atalho gratis para testar a tela.

Sobe o app inteiro em http://localhost:8000 com uma unica diferenca em relacao
ao `python app/main.py` normal: as rotas do chat falam com o `hookify_lab` em vez
do Supabase de producao. Todo o resto do app — login, packs do topbar, Manager —
continua indo para producao, entao a tela funciona igual.

ATUALIZADO em 21/09: as migrations 149/150 JA ESTAO em producao. Este script
continua util como smoke test gratis (sem gastar consulta no chat_readonly de
producao), mas NAO exercita o SupabaseChatStore (PostgREST) nem a RLS de
verdade — para isso, rode `python app/main.py` normal com CHAT_DATABASE_URL
apontando para o pooler de producao (ver backend/.env).

Como os ids do laboratorio SAO os de producao (o lab e um restore), o pack que
voce seleciona no topbar e encontrado no lab, desde que ele exista no restore.
`python scripts/chat_smoke.py --list` mostra quais existem.

    # com ANTHROPIC_API_KEY preenchida em backend/.env:
    python scripts/run_local_chat.py

Recusa rodar se `CHAT_DATABASE_URL` ou `CHAT_LAB_DSN` apontarem para o Supabase.
Nao use este script em servidor: e um atalho de desenvolvimento.
"""
from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Antes de importar o app: kill switch ligado, sandbox no lab, CORS para o Next.
os.environ["CHAT_ENABLED"] = "true"
from scripts.chat_local_lab import assert_sandbox_is_lab, install, list_lab_packs  # noqa: E402

assert_sandbox_is_lab()
# O .env do backend PRECISA ser lido antes: senao a lista dele (que ja tem
# https://localhost:3000, e o frontend em dev serve HTTPS) seria SOBRESCRITA por
# esta linha, e todo preflight voltaria 400 "Disallowed CORS origin".
from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
_cors = [o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()]
for _o in ("http://localhost:3000", "https://localhost:3000", "http://127.0.0.1:3000", "https://127.0.0.1:3000"):
    if _o not in _cors:
        _cors.append(_o)
os.environ["CORS_ORIGINS"] = ",".join(_cors)

import app.main as main  # noqa: E402
from app.routes import chat as chat_routes  # noqa: E402


def _port_busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def run() -> int:
    # O .env do backend ja foi lido no import de app.main (config.load_dotenv).
    from app.core import config

    needed = "OPENAI_API_KEY" if config.CHAT_PROVIDER.startswith("openai") else "ANTHROPIC_API_KEY"
    if not os.environ.get(needed):
        print(f"ERRO: {needed} vazia — toda pergunta falharia com 'api'.")
        print(f"      Preencha a linha {needed}= no arquivo backend/.env e rode de novo.")
        print("      (Sem chave, scripts/chat_smoke.py ainda roda no modo falso, de graca.)")
        return 1

    port = int(os.environ.get("BACKEND_PORT", "8000"))
    if _port_busy(port):
        print(f"ERRO: a porta {port} ja esta ocupada — provavelmente o backend do worktree")
        print("      principal, que NAO tem as rotas do chat (a tela receberia 404).")
        print(f"      Feche aquele terminal, ou rode: BACKEND_PORT=8010 python scripts/run_local_chat.py")
        print("      (ao trocar a porta, ajuste NEXT_PUBLIC_API_BASE_URL em frontend/.env.local)")
        return 1

    install(chat_routes)
    print("=" * 72)
    print("Chat Analista LOCAL — conversas, escopo e sandbox no laboratorio")
    print(f"  sandbox : {os.environ['CHAT_DATABASE_URL'].split('@')[-1]}")
    print(f"  metadados: {os.environ.get('CHAT_LAB_DSN', 'hookify_lab (default)').split('@')[-1]}")
    print("  resto do app: Supabase de PRODUCAO (login, packs, Manager) — leitura normal")
    print(f"  modelo   : {config.CHAT_PROVIDER} / "
          f"{config.CHAT_OPENAI_MODEL if config.CHAT_PROVIDER.startswith('openai') else config.CHAT_MODEL}")
    print(f"  origens CORS: {os.environ['CORS_ORIGINS']}")
    print("=" * 72)
    try:
        for p in list_lab_packs(limit=5):
            print(f"  pack no lab: {p['name']:38} {p['date_start']} a {p['date_stop']}  ({p['linhas']} linhas)")
    except Exception as exc:  # noqa: BLE001
        print(f"  (nao consegui listar packs do lab: {exc})")
    print("=" * 72)
    print(f"Frontend: NEXT_PUBLIC_API_BASE_URL=http://localhost:{port} e `npm run dev`.")
    print("No topbar, selecione um pack DA LISTA ACIMA e ligue 'datas do pack'.\n")

    import uvicorn

    uvicorn.run(main.app, host="127.0.0.1", port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
