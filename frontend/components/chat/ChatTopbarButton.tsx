"use client";

import { IconMessageChatbot } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useChatDrawerStore } from "@/lib/store/chatDrawer";
import { useChatStatus } from "@/lib/hooks/useChat";
import { cn } from "@/lib/utils/cn";

/**
 * Ícone "Analista" no topbar (desktop-only, como os filtros). Um ponto pulsante
 * avisa que há uma resposta em andamento — para quem fechou o drawer e voltou.
 * Mesmo botão dos vizinhos ("Atualizar dados"); com o drawer aberto ele fica
 * ACIONADO (`state-pressed`), como o item ativo da Sidebar. O `ghost` nesse estado
 * é de propósito: a luz do `btn-tonal` vem depois no CSS e apagaria o afundado.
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
          <Button
            type="button"
            variant={open ? "ghost" : "outline"}
            size="icon"
            onClick={() => openDrawer()}
            className={cn("relative hidden shrink-0 md:inline-flex", open && "state-pressed text-white hover:bg-primary hover:text-white")}
            aria-label="Abrir o analista"
            aria-pressed={open}
          >
            <IconMessageChatbot className="h-4 w-4" />
            {busy && <span className={cn("absolute right-1.5 top-1.5 h-2 w-2 animate-pulse rounded-full", open ? "bg-white" : "bg-primary")} aria-hidden />}
          </Button>
        </TooltipTrigger>
        <TooltipContent side="bottom">Analista</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
