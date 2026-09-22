"use client";

import Image from "next/image";
import { useMemo, useState } from "react";
import { IconDots, IconLayoutSidebarLeftCollapse, IconPencil, IconPlus, IconSearch } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { SearchInputWithClear } from "@/components/common/SearchInputWithClear";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { useRenameChatConversation } from "@/lib/hooks/useChat";
import { ChatAccountRow } from "./ChatAccountRow";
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
  /** Só na tela cheia, onde a lista é uma coluna fixa (no drawer ela É o corpo). */
  onCollapse?: () => void;
}

/** Mesmo teto do backend (MAX_TITLE_CHARS): o campo corta antes de a rota recusar. */
const MAX_TITLE_CHARS = 80;

/** Faixas do ChatGPT/Claude: a data sai da linha e vira cabeçalho do grupo. */
const GROUPS = [
  { label: "Hoje", maxDays: 0 },
  { label: "Ontem", maxDays: 1 },
  { label: "Últimos 7 dias", maxDays: 7 },
  { label: "Últimos 30 dias", maxDays: 30 },
  { label: "Mais antigas", maxDays: Infinity },
] as const;

function daysAgo(iso: string | null | undefined): number {
  const t = Date.parse(iso || "");
  if (!Number.isFinite(t)) return Infinity;
  return Math.floor((Date.now() - t) / 86_400_000);
}

function groupOf(c: ChatConversation): string {
  const d = daysAgo(c.updated_at);
  return (GROUPS.find((g) => d <= g.maxDays) ?? GROUPS[GROUPS.length - 1]).label;
}

/**
 * Coluna de conversas, na hierarquia dos chats de referência (Claude, ChatGPT,
 * Grok): identidade + busca + recolher no topo, ação principal logo abaixo, e a
 * lista agrupada por recência — cada linha com UMA linha de texto, o título.
 *
 * O que era a segunda linha (packs e período) virou o `title` da linha: informação
 * que só importa na dúvida entre duas conversas parecidas, e que dobrava a altura
 * de todas as outras.
 */
export function ChatConversationList({ conversations, loading, activeId, busyConversationId, onSelect, onCollapse }: ChatConversationListProps) {
  const [searching, setSearching] = useState(false);
  const [query, setQuery] = useState("");
  const [renomeando, setRenomeando] = useState<string | null>(null);
  const [rascunho, setRascunho] = useState("");
  const rename = useRenameChatConversation();

  const salvarNome = (id: string) => {
    const novo = rascunho.trim();
    setRenomeando(null);
    if (novo) rename.mutate({ conversationId: id, title: novo.slice(0, MAX_TITLE_CHARS) });
  };

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const filtered = (conversations ?? []).filter((c) => !q || (c.title ?? "Nova conversa").toLowerCase().includes(q));
    const byGroup = new Map<string, ChatConversation[]>();
    filtered.forEach((c) => {
      const g = groupOf(c);
      byGroup.set(g, [...(byGroup.get(g) ?? []), c]);
    });
    return GROUPS.map((g) => ({ label: g.label, items: byGroup.get(g.label) ?? [] })).filter((g) => g.items.length > 0);
  }, [conversations, query]);

  const vazio = !conversations || conversations.length === 0;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-1 px-2 pt-2">
        <span className="flex min-w-0 flex-1 items-center px-1">
          <Image src="/logo-hookify-alpha.png" alt="Hookify" width={80} height={21} className="h-[21px] w-[80px]" priority />
        </span>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className={cn(searching && "state-pressed text-white hover:bg-primary hover:text-white")}
          onClick={() => {
            if (searching) setQuery("");
            setSearching((v) => !v);
          }}
          aria-label={searching ? "Fechar a busca" : "Buscar conversa"}
          aria-pressed={searching}
        >
          <IconSearch className="h-4 w-4" />
        </Button>
        {onCollapse && (
          <Button type="button" variant="ghost" size="icon" onClick={onCollapse} aria-label="Recolher a lista">
            <IconLayoutSidebarLeftCollapse className="h-4 w-4" />
          </Button>
        )}
      </div>

      <div className="space-y-2 p-2">
        {searching && (
          <SearchInputWithClear
            value={query}
            onChange={setQuery}
            placeholder="Buscar conversa…"
            size="sm"
            inputClassName="text-xs"
            autoFocus
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setQuery("");
                setSearching(false);
              }
            }}
          />
        )}
        <Button type="button" variant="outline" size="sm" className="w-full justify-start" onClick={() => onSelect(null)}>
          <IconPlus className="h-4 w-4" />
          Nova conversa
        </Button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2 pt-3">
        {loading && !conversations ? (
          <StateSkeleton variant="widget" rows={4} density="compact" />
        ) : vazio ? (
          <StatePanel kind="empty" message="Nenhuma conversa ainda." />
        ) : groups.length === 0 ? (
          <StatePanel kind="empty" message={`Nenhuma conversa com "${query.trim()}".`} layout="inline" />
        ) : (
          groups.map((group) => (
            <section key={group.label} className="mb-3 last:mb-0">
              <h3 className="px-2 pb-1 text-2xs uppercase tracking-wide text-muted-foreground">{group.label}</h3>
              <ul className="space-y-0.5">
                {group.items.map((c) => {
                  const active = c.id === activeId;
                  const titulo = c.title ?? "Nova conversa";
                  return (
                    <li key={c.id} className="group/linha relative">
                      {renomeando === c.id ? (
                        <Input
                          size="sm"
                          autoFocus
                          value={rascunho}
                          maxLength={MAX_TITLE_CHARS}
                          onChange={(e) => setRascunho(e.target.value)}
                          onBlur={() => salvarNome(c.id)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") salvarNome(c.id);
                            if (e.key === "Escape") setRenomeando(null);
                          }}
                          aria-label="Novo nome da conversa"
                          className="text-sm"
                        />
                      ) : (
                        <>
                          <button
                            type="button"
                            onClick={() => onSelect(c.id)}
                            onDoubleClick={() => {
                              setRascunho(titulo);
                              setRenomeando(c.id);
                            }}
                            title={`${titulo}\n${c.pack_ids.length} ${c.pack_ids.length === 1 ? "pack" : "packs"} · ${formatPeriodShort(c.focus_date_start, c.focus_date_stop)}`}
                            className={cn(
                              "focus-inset flex h-auto w-full items-center gap-2 rounded-md border py-1.5 pl-2 pr-8 text-left text-sm transition-colors",
                              active ? "border-primary-30 bg-primary-10 text-foreground" : "border-transparent text-foreground hover:bg-accent"
                            )}
                            aria-current={active ? "true" : undefined}
                          >
                            <span className="min-w-0 flex-1 truncate">{titulo}</span>
                            {busyConversationId === c.id && (
                              <span className="h-2 w-2 flex-shrink-0 animate-pulse rounded-full bg-primary" aria-label="respondendo" />
                            )}
                          </button>
                          {/* Aparece no hover/foco, como nos chats de referência: visível
                              sempre, viraria ruído em toda linha da lista. */}
                          <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                              <button
                                type="button"
                                className="focus-inset absolute right-1 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-sm text-muted-foreground opacity-0 transition-opacity hover:bg-accent hover:text-foreground focus-visible:opacity-100 group-hover/linha:opacity-100 data-[state=open]:opacity-100"
                                aria-label={`Opções de ${titulo}`}
                              >
                                <IconDots className="h-4 w-4" />
                              </button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end" className="w-40">
                              <DropdownMenuItem
                                onSelect={() => {
                                  setRascunho(titulo);
                                  setRenomeando(c.id);
                                }}
                                className="flex items-center gap-2"
                              >
                                <IconPencil className="h-4 w-4" />
                                Renomear
                              </DropdownMenuItem>
                            </DropdownMenuContent>
                          </DropdownMenu>
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))
        )}
      </div>

      <ChatAccountRow />
    </div>
  );
}
