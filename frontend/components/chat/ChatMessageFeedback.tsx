"use client";

import { useState } from "react";
import { IconThumbDown, IconThumbUp } from "@tabler/icons-react";
import { showError } from "@/lib/utils/toast";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { ChatMessage } from "@/lib/api/schemas";
import { useChatFeedback } from "@/lib/hooks/useChat";
import { cn } from "@/lib/utils/cn";

/** O mesmo teto do backend (MAX_FEEDBACK_CHARS) e do CHECK da migration 177. */
const MAX_FEEDBACK_CHARS = 2000;

const PRESSED = "state-pressed text-white hover:bg-primary hover:text-white";

/**
 * 👍/👎 e comentário de uma resposta — a fase de teste interno julga a resposta NA
 * HORA, vendo o que esperava, em vez de recontar depois. O clique no polegar grava a
 * nota e abre o comentário (opcional: a nota sozinha já vale); clicar de novo no
 * mesmo polegar desfaz tudo.
 */
export function ChatMessageFeedback({ message }: { message: ChatMessage }) {
  const feedback = useChatFeedback();
  const [aberto, setAberto] = useState(false);
  const [rascunho, setRascunho] = useState("");
  const conversationId = message.conversation_id;
  if (!conversationId) return null;

  const rating = message.feedback_rating ?? null;
  const comentario = message.feedback_text ?? null;

  const salvar = (novaNota: 1 | -1 | null, texto: string | null) =>
    feedback.mutate(
      { conversationId, messageId: message.id, rating: novaNota, text: texto },
      { onError: () => showError("Não consegui salvar sua avaliação. Tente de novo.") }
    );

  const clicar = (nota: 1 | -1) => {
    if (rating === nota) {
      salvar(null, null);
      setAberto(false);
      return;
    }
    salvar(nota, comentario);
    setRascunho(comentario ?? "");
    setAberto(true);
  };

  const enviar = () => {
    salvar(rating, rascunho.trim() || null);
    setAberto(false);
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1">
        <Button
          type="button"
          variant="ghost"
          size="icon"
          onClick={() => clicar(1)}
          className={cn(rating === 1 ? PRESSED : "text-muted-foreground hover:text-foreground")}
          aria-label="Boa resposta"
          aria-pressed={rating === 1}
        >
          <IconThumbUp className="h-4 w-4" />
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          onClick={() => clicar(-1)}
          className={cn(rating === -1 ? PRESSED : "text-muted-foreground hover:text-foreground")}
          aria-label="Resposta ruim"
          aria-pressed={rating === -1}
        >
          <IconThumbDown className="h-4 w-4" />
        </Button>
        {rating !== null && !aberto && (
          <Button
            type="button"
            variant="link"
            size="sm"
            className="text-xs text-muted-foreground"
            onClick={() => {
              setRascunho(comentario ?? "");
              setAberto(true);
            }}
          >
            {comentario ? "Comentário enviado · editar" : "Adicionar comentário"}
          </Button>
        )}
      </div>

      {aberto && rating !== null && (
        <div className="space-y-2">
          <Textarea
            rows={3}
            autoFocus
            value={rascunho}
            maxLength={MAX_FEEDBACK_CHARS}
            onChange={(e) => setRascunho(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                enviar();
              }
              if (e.key === "Escape") setAberto(false);
            }}
            placeholder={rating === -1 ? "O que estava errado, ou o que você esperava ver?" : "O que foi útil? (opcional)"}
            aria-label="Comentário sobre a resposta"
          />
          <div className="flex justify-end gap-3">
            <Button type="button" variant="outline" size="sm" onClick={() => setAberto(false)}>
              Agora não
            </Button>
            <Button type="button" size="sm" onClick={enviar}>
              Enviar
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
