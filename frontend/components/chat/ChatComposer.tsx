"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { IconArrowUp, IconPlayerStopFilled } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils/cn";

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
  /** Há resposta em andamento NESTA conversa: o enviar dá lugar ao parar. */
  responding?: boolean;
  onCancel?: () => void;
  cancelling?: boolean;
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
 * - A caixa é o nível 1 com borda no nível 2 — um degrau acima da região de leitura, que
 *   aqui está no nível 0. O `bg-input` das primitivas (nível 3) supõe campo DENTRO de um
 *   cartão; solto sobre a página ele virava o objeto mais claro da tela.
 * - O seletor usa a variante `ghost` do próprio primitivo (sem borda, fundo ou degradê).
 *   Ele é um gatilho DENTRO de um campo, e o contorno padrão faria moldura dentro de
 *   moldura. Tentar apagar o degradê por className não funciona: `control-lit` é CSS
 *   fora das utilidades e vence o call site.
 *
 * A altura acompanha o texto até um teto (`MAX_H`), e só aí aparece rolagem: linha
 * quebrada por largura também conta, então contar quebras de linha não serve.
 */
export function ChatComposer({ disabled, disabledReason, sending, onSend, prefill, onPrefillConsumed, models = [], model, onModelChange, responding, onCancel, cancelling }: ChatComposerProps) {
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
      <div className={cn("mx-auto w-full max-w-3xl rounded-md border border-surface-2 bg-card focus-within:border-primary", disabled && "cursor-not-allowed")}>
        <Textarea
          ref={ref}
          value={text}
          onChange={(e) => setText(e.target.value.slice(0, MAX_CHARS))}
          onKeyDown={onKeyDown}
          rows={1}
          disabled={disabled || sending}
          placeholder={disabled ? disabledReason ?? "Indisponível" : sending ? "Aguardando a resposta…" : "Pergunte sobre os packs selecionados…"}
          aria-label="Pergunta para o analista"
          className="disabled:pointer-events-none border-0 bg-transparent px-3 pb-1 pt-3 hover:border-0 focus-visible:border-0"
        />
        <div className="flex items-center justify-end gap-3 px-2 pb-2">
          {models.length > 1 && model && onModelChange && (
            <Select value={model} onValueChange={onModelChange} disabled={sending}>
              <SelectTrigger variant="ghost" size="xs" className="w-auto gap-1" aria-label="Modelo do analista">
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
          {/* Enviar e parar ocupam o MESMO lugar, nunca os dois ao mesmo tempo: enquanto
              a resposta corre nao ha o que enviar, e parar e a unica ação possivel ali. */}
          {responding && onCancel ? (
            <Button type="button" variant="destructive" size="icon" onClick={onCancel} disabled={cancelling} aria-label="Parar a resposta">
              <IconPlayerStopFilled className="h-4 w-4" />
            </Button>
          ) : (
            <Button type="button" size="icon" onClick={submit} disabled={disabled || sending || !text.trim()} aria-label="Enviar">
              <IconArrowUp className="h-4 w-4" />
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
