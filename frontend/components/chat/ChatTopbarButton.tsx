"use client";

import { IconMessageChatbot } from "@tabler/icons-react";

import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useChatDrawerStore } from "@/lib/store/chatDrawer";
import { useChatStatus } from "@/lib/hooks/useChat";
import { cn } from "@/lib/utils/cn";

/**
 * Ícone "Analista" no topbar (desktop-only, como os filtros). Um ponto pulsante
 * avisa que há uma resposta em andamento — para quem fechou o drawer e voltou.
 */
export function ChatTopbarButton() {
  const open = useChatDrawerStore((s) => s.open);
  const openDrawer = useChatDrawerStore((s) => s.openDrawer);
  const { data: status } = useChatStatus(true);
  const busy = !!status?.busy;

  return (
    <TooltipProvider delayDuration={200}>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            onClick={() => openDrawer()}
            className={cn("relative hidden rounded-lg p-2 transition-colors hover:bg-border md:flex", open && "bg-border")}
            aria-label="Abrir o analista"
            aria-pressed={open}
          >
            <IconMessageChatbot className="h-5 w-5 text-text" />
            {busy && <span className="absolute right-1.5 top-1.5 h-2 w-2 animate-pulse rounded-full bg-brand" aria-hidden />}
          </button>
        </TooltipTrigger>
        <TooltipContent side="bottom">Analista</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
