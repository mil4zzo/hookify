import type { ChatMessage, ChatWidget } from "@/lib/api/schemas";

export type ChatSegment = { kind: "text"; text: string } | { kind: "widget"; widget: ChatWidget };

const PLACEHOLDER = /\{\{(lista-\d+)\}\}/;

/**
 * A resposta em pedaços: texto e as tabelas que o modelo citou por `{{lista-1}}`. Id que
 * não existe some (o modelo inventou ou copiou de outra resposta); tabela que ele esqueceu
 * de citar entra no fim — o dado veio, e o botão "Ver no Manager" está nela.
 */
export function splitByWidgets(content: string, message: Pick<ChatMessage, "tool_calls">): ChatSegment[] {
  const byId = new Map<string, ChatWidget>();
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

export type ChatValueType = "money" | "percent" | "number";
export type DeltaTone = "better" | "worse" | "neutral";

/**
 * Um número contra a referência (média do período, período anterior). Porcentagem compara
 * em pontos (p.p.), o resto em %; `melhor` diz que lado é bom (custo: menor). Sem
 * referência ou sem valor: null — a tela não inventa variação.
 */
export function metricDelta(
  value: number | null | undefined,
  ref: number | null | undefined,
  tipo: ChatValueType,
  melhor: "maior" | "menor" | null | undefined,
  locale: string,
): { text: string; tone: DeltaTone } | null {
  if (value == null || ref == null || !Number.isFinite(value) || !Number.isFinite(ref)) return null;
  const diff = tipo === "percent" ? value - ref : ref === 0 ? null : ((value - ref) / Math.abs(ref)) * 100;
  if (diff == null) return null;
  const sign = diff > 0 ? "+" : diff < 0 ? "−" : "";
  const abs = Math.abs(diff).toLocaleString(locale, { maximumFractionDigits: tipo === "percent" ? 1 : 0 });
  const text = `${sign}${abs}${tipo === "percent" ? " p.p." : "%"}`;
  const up = diff > 0;
  const tone: DeltaTone = !melhor || diff === 0 ? "neutral" : (melhor === "maior") === up ? "better" : "worse";
  return { text, tone };
}

/** O melhor de cada linha numa comparação (índices empatados ganham juntos); nenhum sem `melhor`. */
export function bestIndexes(values: (number | null | undefined)[], melhor: "maior" | "menor" | null | undefined): number[] {
  if (!melhor) return [];
  const nums = values.map((v) => (typeof v === "number" && Number.isFinite(v) ? v : null));
  const present = nums.filter((v): v is number => v != null);
  if (present.length < 2) return [];
  const target = melhor === "maior" ? Math.max(...present) : Math.min(...present);
  return nums.flatMap((v, i) => (v === target ? [i] : []));
}
