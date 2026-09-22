"use client";

import { useEffect, useState } from "react";
import { IconAlertTriangle, IconCheck, IconChevronDown, IconChevronRight, IconLoader2 } from "@tabler/icons-react";

import type { ChatMessage } from "@/lib/api/schemas";
import { formatCostUsd, formatElapsed, formatQueryMs, formatRows, messageModelId, summarizeProgress } from "@/lib/chat/format";
import { cn } from "@/lib/utils/cn";

function parseTs(v: string | null | undefined): number | null {
  if (!v) return null;
  const t = Date.parse(v);
  return Number.isFinite(t) ? t : null;
}

/** Contador de tempo decorrido desde `since` (ISO), atualizado a cada segundo. */
function useElapsedSince(since: string | null | undefined, running: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [running]);
  const start = parseTs(since);
  return start === null ? 0 : Math.max(0, now - start);
}

function ProgressLine({ entry }: { entry: ChatMessage["progress"][number] }) {
  const failed = !!entry.error;
  return (
    <li className="flex items-start gap-2 text-xs">
      {failed ? <IconAlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-shrink-0 text-warning" /> : <IconCheck className="mt-0.5 h-3.5 w-3.5 flex-shrink-0 text-success" />}
      <span className="min-w-0 flex-1">
        <span className={cn("text-foreground", failed && "text-warning")}>{entry.purpose}</span>
        <span className="text-muted-foreground">
          {" · "}
          {failed ? `falhou (${entry.error})` : [formatRows(entry.rows), formatQueryMs(entry.ms)].filter(Boolean).join(" · ")}
        </span>
      </span>
    </li>
  );
}

/**
 * Enquanto responde: "Lendo sua pergunta…" antes do primeiro passo, lista que
 * cresce e contador de tempo. Ao terminar: colapsa em "3 consultas · 42 s";
 * expandido mostra cada passo, o SQL e — no rodapé — qual modelo respondeu e quanto
 * custou. Fechado, a linha só diz tempo e número de consultas: é o que os chats mostram,
 * e é a informação que serve de relance. Modelo importa quando se está comparando, e aí
 * o detalhe está a um clique.
 */
export function ChatProgress({ message, modelLabelOf }: { message: ChatMessage; modelLabelOf?: (id: string | null) => string | null }) {
  const running = message.status === "pending";
  const elapsed = useElapsedSince(message.created_at, running);
  const [expanded, setExpanded] = useState(false);
  const queries = message.tool_calls.filter((c) => c.tool === "run_query" && typeof c.input?.sql === "string");

  if (running) {
    return (
      <div className="space-y-2" aria-live="polite">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          <span>{message.progress.length === 0 ? "Lendo sua pergunta…" : "Analisando…"}</span>
          <span className="ml-auto tabular-nums">{formatElapsed(elapsed)}</span>
        </div>
        {message.progress.length > 0 && (
          <ul className="space-y-1">
            {message.progress.map((p) => (
              <ProgressLine key={p.step} entry={p} />
            ))}
          </ul>
        )}
      </div>
    );
  }

  if (message.progress.length === 0) return null;

  return (
    <div className="space-y-1">
      <button type="button" onClick={() => setExpanded((v) => !v)} className="focus-inset flex h-auto items-center gap-1 rounded-sm text-xs text-muted-foreground hover:text-foreground" aria-expanded={expanded}>
        {summarizeProgress(message)}
        {expanded ? <IconChevronDown className="h-3.5 w-3.5" /> : <IconChevronRight className="h-3.5 w-3.5" />}
      </button>
      {expanded && (
        <div className="space-y-2 rounded-md border border-border bg-background p-2">
          <ul className="space-y-1">
            {message.progress.map((p) => (
              <ProgressLine key={p.step} entry={p} />
            ))}
          </ul>
          {(modelLabelOf?.(messageModelId(message)) || formatCostUsd(message)) && (
            <p className="text-2xs text-muted-foreground">
              {[modelLabelOf?.(messageModelId(message)), formatCostUsd(message)].filter(Boolean).join(" · ")}
            </p>
          )}
          {queries.length > 0 && (
            <details className="text-xs">
              <summary className="focus-inset cursor-pointer rounded-sm text-muted-foreground hover:text-foreground">ver consultas ({queries.length})</summary>
              <div className="mt-1 space-y-2">
                {queries.map((q, i) => (
                  <pre key={i} className="overflow-x-auto rounded-md border border-border p-2 text-2xs">
                    {String(q.input.sql)}
                  </pre>
                ))}
              </div>
            </details>
          )}
        </div>
      )}
    </div>
  );
}
