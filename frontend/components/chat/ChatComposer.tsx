"use client";

import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { IconSend } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

interface ChatComposerProps {
  disabled: boolean;
  /** Texto mostrado no campo quando desabilitado (o motivo, na língua do usuário). */
  disabledReason?: string;
  sending: boolean;
  onSend: (text: string) => void;
  /** Preenche o campo (ex.: "Tentar de novo"). */
  prefill?: string | null;
  onPrefillConsumed?: () => void;
}

const MAX_CHARS = 4000;

export function ChatComposer({ disabled, disabledReason, sending, onSend, prefill, onPrefillConsumed }: ChatComposerProps) {
  const [text, setText] = useState("");
  const ref = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (prefill) {
      setText(prefill);
      onPrefillConsumed?.();
      ref.current?.focus();
    }
  }, [prefill, onPrefillConsumed]);

  const submit = useCallback(() => {
    const t = text.trim();
    if (!t || disabled || sending) return;
    onSend(t.slice(0, MAX_CHARS));
    setText("");
  }, [text, disabled, sending, onSend]);

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  const rows = Math.min(5, Math.max(1, text.split("\n").length));

  return (
    <div className="border-t border-border bg-surface p-3">
      <div className="flex items-end gap-2">
        <Textarea
          ref={ref}
          value={text}
          onChange={(e) => setText(e.target.value.slice(0, MAX_CHARS))}
          onKeyDown={onKeyDown}
          rows={rows}
          disabled={disabled || sending}
          placeholder={disabled ? disabledReason ?? "Indisponível" : sending ? "Aguardando a resposta…" : "Pergunte sobre os packs selecionados…"}
          aria-label="Pergunta para o analista"
        />
        <Button type="button" size="icon" onClick={submit} disabled={disabled || sending || !text.trim()} aria-label="Enviar">
          <IconSend className="h-4 w-4" />
        </Button>
      </div>
      <div className="mt-1 flex justify-between text-2xs text-muted-foreground">
        <span>Enter envia · Shift+Enter quebra linha</span>
        {text.length > MAX_CHARS * 0.8 && (
          <span>
            {text.length}/{MAX_CHARS}
          </span>
        )}
      </div>
    </div>
  );
}
