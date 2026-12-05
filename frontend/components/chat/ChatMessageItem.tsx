"use client";

import { IconInfoCircle } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { InlineNotice } from "@/components/common/States";
import type { ChatMessage, ChatWidget } from "@/lib/api/schemas";
import { describeMessageOutcome } from "@/lib/chat/format";
import { splitByWidgets } from "@/lib/chat/widgets";
import { ChatListWidget } from "./ChatListWidget";
import { ChatAdsWidget } from "./widgets/ChatAdsWidget";
import { ChatSeriesWidget } from "./widgets/ChatSeriesWidget";
import { ChatVideoWidget } from "./widgets/ChatVideoWidget";
import { ChatMarkdown } from "./ChatMarkdown";
import { ChatMessageFeedback } from "./ChatMessageFeedback";
import { ChatProgress } from "./ChatProgress";

/** Os mesmos do backend (_FEEDBACK_STATUSES em routes/chat.py). */
const FEEDBACK_STATUSES = new Set<string>(["complete", "partial", "failed"]);

interface ChatMessageItemProps {
  message: ChatMessage;
  /** Reenvia a pergunta anterior (estados `failed` com retry). */
  onRetry?: () => void;
  /** Só na mensagem `pending`. */
  onCancel?: () => void;
  cancelling?: boolean;
  /** Rótulo do modelo que respondeu (vem do /chat/status); null esconde a marca. */
  modelLabelOf?: (id: string | null) => string | null;
}

export function ChatMessageItem({ message, onRetry, onCancel, cancelling, modelLabelOf }: ChatMessageItemProps) {
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] whitespace-pre-wrap rounded-lg bg-card px-3 py-2 text-sm text-foreground">{message.content}</div>
      </div>
    );
  }

  if (message.role === "system") {
    return (
      <div className="flex items-center justify-center gap-1.5 text-xs text-muted-foreground">
        <IconInfoCircle className="h-3.5 w-3.5 flex-shrink-0" />
        {message.content}
      </div>
    );
  }

  const outcome = describeMessageOutcome(message);
  const pending = message.status === "pending";

  return (
    <div className="space-y-2">
      {pending && (
        <div>
          <ChatProgress message={message} modelLabelOf={modelLabelOf} />
          {onCancel && (
            <div className="mt-2 flex justify-end">
              <Button type="button" variant="outline" size="sm" onClick={onCancel} disabled={cancelling}>
                {cancelling ? "Parando…" : "Parar"}
              </Button>
            </div>
          )}
        </div>
      )}
      {outcome && (
        <InlineNotice
          tone={outcome.tone}
          action={
            outcome.retry && onRetry ? (
              <Button type="button" variant="outline" size="sm" onClick={onRetry}>
                Tentar de novo
              </Button>
            ) : undefined
          }
        >
          <span className="font-medium">{outcome.text}</span>
          {outcome.hint && <span className="text-muted-foreground"> {outcome.hint}</span>}
        </InlineNotice>
      )}
      {!pending && message.content && (
        <div className="space-y-2">
          {/* Acima da resposta, como nos chats que o usuario ja usa: primeiro o "pensou
              por", depois o texto. Embaixo, virava rodape que ninguem lia. */}
          <ChatProgress message={message} modelLabelOf={modelLabelOf} />
          {splitByWidgets(message.content, message).map((seg, i) =>
            seg.kind === "text" ? <ChatMarkdown key={i} content={seg.text} /> : <ChatWidgetView key={seg.widget.id} widget={seg.widget} />,
          )}
        </div>
      )}
      {!pending && !message.content && message.progress.length > 0 && <ChatProgress message={message} modelLabelOf={modelLabelOf} />}
      {/* Avaliação: só em resposta que terminou (a cancelada foi interrompida por quem
          avaliaria) e nunca na linha otimista, que ainda nem existe no servidor. */}
      {FEEDBACK_STATUSES.has(message.status) && !message.id.startsWith("optimistic") && <ChatMessageFeedback message={message} />}
    </div>
  );
}

function ChatWidgetView({ widget }: { widget: ChatWidget }) {
  switch (widget.type) {
    case "anuncios":
      return <ChatAdsWidget widget={widget} />;
    case "video":
      return <ChatVideoWidget widget={widget} />;
    case "serie":
      return <ChatSeriesWidget widget={widget} />;
    default:
      return <ChatListWidget widget={widget} />;
  }
}
