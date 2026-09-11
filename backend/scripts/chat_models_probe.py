# -*- coding: utf-8 -*-
"""Que modelos esta maquina consegue chamar, com as chaves que estao no .env?

Responde em segundos e por quase nada: lista os modelos que a chave enxerga e
faz um ping de 1 token no candidato de cada provedor. Serve para escolher o
`CHAT_MODEL`/`CHAT_OPENAI_MODEL` sem descobrir na tela, e para distinguir
"chave errada" de "conta bloqueada" (ex.: a Anthropic recusa TUDO com
"Identity verification is required" ate a organizacao ser verificada).

    python scripts/chat_models_probe.py
    python scripts/chat_models_probe.py --openai-models gpt-5,gpt-4.1

Nunca imprime a chave.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import config  # noqa: E402  (carrega o backend/.env)

DEFAULT_ANTHROPIC = ["claude-opus-5", "claude-sonnet-5", "claude-haiku-4-5-20251001"]
DEFAULT_OPENAI = ["gpt-5", "gpt-5-mini", "gpt-4.1", "gpt-4.1-mini", "o4-mini"]
PING = [{"role": "user", "content": "oi"}]


def _mask(key: str) -> str:
    return f"{key[:7]}...{key[-4:]}" if len(key) > 12 else "(curta demais)"


def probe_anthropic(models: list[str]) -> None:
    key = os.environ.get("ANTHROPIC_API_KEY") or ""
    print(f"\n== Anthropic — chave {'presente ' + _mask(key) if key else 'AUSENTE'}")
    if not key:
        print("   (preencha ANTHROPIC_API_KEY= em backend/.env)")
        return
    try:
        import anthropic
    except ImportError:
        print("   SDK `anthropic` nao instalada neste venv.")
        return
    client = anthropic.Anthropic(api_key=key, max_retries=0)
    for model in models:
        try:
            r = client.messages.create(model=model, max_tokens=1, messages=PING)
            print(f"   {model:30} OK  ({r.usage.input_tokens} tokens de entrada)")
        except Exception as exc:  # noqa: BLE001
            print(f"   {model:30} {_describe(exc)}")


def probe_openai(models: list[str]) -> None:
    key = os.environ.get("OPENAI_API_KEY") or ""
    print(f"\n== OpenAI — chave {'presente ' + _mask(key) if key else 'AUSENTE'}")
    if not key:
        print("   (preencha OPENAI_API_KEY= em backend/.env)")
        return
    try:
        import openai
    except ImportError:
        print("   SDK `openai` nao instalada neste venv.")
        return
    client = openai.OpenAI(api_key=key, max_retries=0)
    try:
        disponiveis = sorted(m.id for m in client.models.list().data)
        chat = [m for m in disponiveis if m.startswith(("gpt-", "o1", "o3", "o4", "chatgpt"))]
        print(f"   a chave enxerga {len(disponiveis)} modelos; de conversa: {', '.join(chat[:14])}"
              + (" ..." if len(chat) > 14 else ""))
    except Exception as exc:  # noqa: BLE001
        print(f"   nao consegui listar os modelos: {_describe(exc)}")
        chat = []
    for model in models:
        if chat and model not in chat:
            print(f"   {model:30} (fora da lista desta chave)")
            continue
        try:
            r = client.chat.completions.create(model=model, max_completion_tokens=16, messages=PING)
            print(f"   {model:30} OK  ({r.usage.prompt_tokens} tokens de entrada)")
        except Exception as exc:  # noqa: BLE001
            print(f"   {model:30} {_describe(exc)}")


def _describe(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    msg = ""
    resp = getattr(exc, "response", None)
    if resp is not None:
        try:
            msg = resp.json().get("error", {}).get("message", "")
        except Exception:  # noqa: BLE001
            msg = ""
    return f"{status or type(exc).__name__}: {msg or str(exc)[:110]}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Modelos alcancaveis com as chaves do backend/.env")
    ap.add_argument("--anthropic-models", default=",".join(DEFAULT_ANTHROPIC))
    ap.add_argument("--openai-models", default=",".join(DEFAULT_OPENAI))
    args = ap.parse_args()
    print(f"provedor configurado: CHAT_PROVIDER={config.CHAT_PROVIDER} "
          f"(modelo: {config.CHAT_OPENAI_MODEL if config.CHAT_PROVIDER.startswith('openai') else config.CHAT_MODEL})")
    probe_anthropic([m.strip() for m in args.anthropic_models.split(",") if m.strip()])
    probe_openai([m.strip() for m in args.openai_models.split(",") if m.strip()])
    print("\nPonha o escolhido em backend/.env: CHAT_PROVIDER=openai e CHAT_OPENAI_MODEL=<modelo>.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
