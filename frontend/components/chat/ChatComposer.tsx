"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { IconArrowUp } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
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
  /** Modelos oferecidos (vêm do /chat/status). Com um só, o seletor não aparece. */
  models?: { id: string; label: string }[];
  model?: string | null;
  onModelChange?: (model: string) => void;
}

const MAX_CHARS = 4000;
/** Teto da caixa de texto, em pixels — ~8 linhas. Daí em diante, rolagem interna. */
const MAX_H = 200;

/**
 * Campo de pergunta: UMA caixa, na mesma coluna de leitura das mensagens, com o seletor
 * de modelo e o enviar POR DENTRO — o formato que o usuário já conhece de outros chats.
 *
 * Três decisões de superfície que fogem do óbvio, e por quê:
 * - Sem barra própria. O composer fica no nível da região de leitura (0), sem borda de
 *   topo e sem fundo de barra: quem desenha o limite é a própria caixa do campo. Uma
 *   faixa de largura total empurrava o chat para dentro de um rodapé.
 * - A caixa é o nível 2 com borda no nível 3, que é o que o padrão manda para campo. No
 *   nível 3 (o `bg-input` das primitivas) ela era o objeto mais claro da tela, brigando
 *   com a leitura das respostas.
 * - O seletor é chapado (sem borda, sem degradê). Ele é um gatilho DENTRO de um campo, e
 *   o contorno padrão faria moldura dentro de moldura — o que o padrão visual desaconselha
 *   para item que já vive dentro de um controle.
 *
 * A altura acompanha o texto até um teto (`MAX_H`), e só aí aparece rolagem: linha
 * quebrada por largura também conta, então contar quebras de linha não serve.
 */
export function ChatComposer({ disabled, disabledReason, sending, onSend, prefill, onPrefillConsumed, models = [], model, onModelChange }: ChatComposerProps) {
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

  // Cresce com o conteudo ate o teto. `height: auto` antes de medir e o que permite
  // ENCOLHER quando o texto diminui (senao o scrollHeight ja vem inflado pela altura atual).
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    const full = el.scrollHeight;
    el.style.height = `${Math.min(full, MAX_H)}px`;
    el.style.overflowY = full > MAX_H ? "auto" : "hidden";
  }, [text]);

  return (
    <div className="bg-background px-3 pb-3">
      <div className="mx-auto w-full max-w-3xl rounded-md border border-surface-3 bg-surface-2 focus-within:border-primary">
        <Textarea
          ref={ref}
          value={text}
          onChange={(e) => setText(e.target.value.slice(0, MAX_CHARS))}
          onKeyDown={onKeyDown}
          rows={1}
          disabled={disabled || sending}
          placeholder={disabled ? disabledReason ?? "Indisponível" : sending ? "Aguardando a resposta…" : "Pergunte sobre os packs selecionados…"}
          aria-label="Pergunta para o analista"
          className="border-0 bg-transparent px-3 pb-1 pt-3 hover:border-0 focus-visible:border-0"
        />
        <div className="flex items-center justify-end gap-3 px-2 pb-2">
          {models.length > 1 && model && onModelChange && (
            <Select value={model} onValueChange={onModelChange} disabled={sending}>
              <SelectTrigger
                size="xs"
                className="w-auto gap-1 border-0 bg-transparent bg-none text-muted-foreground hover:border-0 hover:bg-accent hover:text-foreground"
                aria-label="Modelo do analista"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {models.map((m) => (
                  <SelectItem key={m.id} value={m.id}>
                    {m.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          {text.length > MAX_CHARS * 0.8 && (
            <span className="text-2xs text-muted-foreground">
              {text.length}/{MAX_CHARS}
            </span>
          )}
          <Button type="button" size="icon" onClick={submit} disabled={disabled || sending || !text.trim()} aria-label="Enviar">
            <IconArrowUp className="h-4 w-4" />
          </Button>
        </div>
      </div>
    </div>
  );
}
