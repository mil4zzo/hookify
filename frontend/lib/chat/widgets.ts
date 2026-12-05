import type { ChatListWidget, ChatMessage } from "@/lib/api/schemas";

export type ChatSegment = { kind: "text"; text: string } | { kind: "widget"; widget: ChatListWidget };

const PLACEHOLDER = /\{\{(lista-\d+)\}\}/;

/**
 * A resposta em pedaços: texto e as tabelas que o modelo citou por `{{lista-1}}`. Id que
 * não existe some (o modelo inventou ou copiou de outra resposta); tabela que ele esqueceu
 * de citar entra no fim — o dado veio, e o botão "Ver no Manager" está nela.
 */
export function splitByWidgets(content: string, message: Pick<ChatMessage, "tool_calls">): ChatSegment[] {
  const byId = new Map<string, ChatListWidget>();
  for (const call of message.tool_calls) if (call.widget) byId.set(call.widget.id, call.widget);
  const used = new Set<string>();
  const parts = content.split(new RegExp(PLACEHOLDER.source, "g"));
  const out: ChatSegment[] = [];
  parts.forEach((part, i) => {
    if (i % 2 === 0) {
      if (part.trim()) out.push({ kind: "text", text: part });
      return;
    }
    const widget = byId.get(part);
    if (widget && !used.has(part)) {
      used.add(part);
      out.push({ kind: "widget", widget });
    }
  });
  for (const [id, widget] of byId) if (!used.has(id)) out.push({ kind: "widget", widget });
  return out;
}
