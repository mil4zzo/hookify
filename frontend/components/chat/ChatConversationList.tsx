"use client";

import { IconPlus } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { StatePanel, StateSkeleton } from "@/components/common/States";
import type { ChatConversation } from "@/lib/api/schemas";
import { formatPeriodShort } from "@/lib/chat/format";
import { cn } from "@/lib/utils/cn";

interface ChatConversationListProps {
  conversations: ChatConversation[] | undefined;
  loading: boolean;
  activeId: string | null;
  busyConversationId?: string | null;
  onSelect: (id: string | null) => void;
}

function relativeDay(iso: string | null | undefined): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "";
  const days = Math.floor((Date.now() - t) / 86_400_000);
  if (days <= 0) return "hoje";
  if (days === 1) return "ontem";
  if (days < 7) return `há ${days} dias`;
  return new Date(t).toLocaleDateString("pt-BR", { day: "2-digit", month: "short" });
}

export function ChatConversationList({ conversations, loading, activeId, busyConversationId, onSelect }: ChatConversationListProps) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="border-b border-border p-2">
        <Button type="button" variant="outline" size="sm" className="w-full" onClick={() => onSelect(null)}>
          <IconPlus className="h-4 w-4" />
          Nova conversa
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-2">
        {loading && !conversations ? (
          <StateSkeleton variant="widget" rows={4} density="compact" />
        ) : !conversations || conversations.length === 0 ? (
          <StatePanel kind="empty" message="Nenhuma conversa ainda." />
        ) : (
          <ul className="space-y-1">
            {conversations.map((c) => {
              const active = c.id === activeId;
              return (
                <li key={c.id}>
                  <button
                    type="button"
                    onClick={() => onSelect(c.id)}
                    className={cn("focus-inset flex h-auto w-full flex-col items-start gap-0.5 rounded-md px-2 py-1.5 text-left transition-colors", active ? "state-pressed text-white" : "text-foreground hover:bg-accent")}
                    aria-current={active ? "true" : undefined}
                  >
                    <span className="flex w-full items-center gap-2">
                      <span className="min-w-0 flex-1 truncate text-sm">{c.title ?? "Nova conversa"}</span>
                      {busyConversationId === c.id && <span className={cn("h-2 w-2 flex-shrink-0 animate-pulse rounded-full", active ? "bg-white" : "bg-primary")} aria-label="respondendo" />}
                    </span>
                    <span className={cn("flex w-full items-center gap-2 text-2xs", active ? "text-white/80" : "text-muted-foreground")}>
                      <span className="truncate">
                        {c.pack_ids.length} {c.pack_ids.length === 1 ? "pack" : "packs"} · {formatPeriodShort(c.focus_date_start, c.focus_date_stop)}
                      </span>
                      <span className="ml-auto flex-shrink-0">{relativeDay(c.updated_at)}</span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}
