"use client";

import type { ChatSeriesWidget as ChatSeriesWidgetData } from "@/lib/api/schemas";
import { formatPeriodShort } from "@/lib/chat/format";
import { metricDelta } from "@/lib/chat/widgets";
import { cn } from "@/lib/utils/cn";
import { DELTA_TONE_CLASS, WidgetCard, WidgetFooter, useChatValueFormat } from "./shared";

const ddmm = (iso: string) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;

/**
 * chart_series: com 1 métrica, a LINHA por dia com o valor do período tracejado; com 2 ou
 * 3, o PAINEL — cada métrica com o total, a variação contra o período anterior e as
 * barrinhas por dia. Total é a conta do período (ex.: gasto ÷ resultados), não média de dias.
 */
export function ChatSeriesWidget({ widget }: { widget: ChatSeriesWidgetData }) {
  return (
    <WidgetCard>
      {widget.formato === "linha" && widget.metricas[0] ? <Line widget={widget} /> : <Panel widget={widget} />}
      <WidgetFooter actions={[{ label: "Ver no Manager", href: widget.ver_no_manager }]} />
    </WidgetCard>
  );
}

function Line({ widget }: { widget: ChatSeriesWidgetData }) {
  const { format, locale } = useChatValueFormat();
  const m = widget.metricas[0];
  const pts = widget.pontos.map((p, i) => ({ i, dia: p.dia, v: typeof p[m.campo] === "number" ? (p[m.campo] as number) : null }));
  const vals = pts.flatMap((p) => (p.v == null ? [] : [p.v]));
  const avg = widget.periodo[m.campo] ?? null;
  const last = [...pts].reverse().find((p) => p.v != null) ?? null;
  const d = last ? metricDelta(last.v, avg, m.tipo, m.melhor, locale) : null;

  const W = 500;
  const H = 150;
  // Eixo do menor ao maior valor (com folga): começar no zero achataria a variação no topo.
  const hi = Math.max(...vals, avg ?? -Infinity);
  const lo = Math.min(...vals, avg ?? Infinity);
  const pad = (hi - lo) * 0.15 || Math.abs(hi) * 0.1 || 1;
  const top = hi + pad;
  const bottom = Math.max(0, lo - pad);
  const x = (i: number) => (pts.length > 1 ? (i / (pts.length - 1)) * W : W / 2);
  const y = (v: number) => H - ((v - bottom) / (top - bottom)) * H;
  // Dia sem valor (sem entrega, sem resultado) interrompe a linha em vez de inventar o caminho.
  const path = pts.map((p, k) => (p.v == null ? "" : `${k > 0 && pts[k - 1].v != null ? "L" : "M"}${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`)).join(" ");

  return (
    <div className="flex flex-col gap-2 p-3">
      <div className="flex items-end justify-between gap-3">
        <div className="flex flex-col">
          <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">
            {m.rotulo} por dia{widget.anuncios?.length ? ` · ${widget.anuncios.length} anúncio(s)` : ""}
          </span>
          <span className="text-xl font-semibold tabular-nums text-foreground">
            {format(last?.v, m.tipo, widget.moeda)}
            {d && <span className={cn("ml-2 text-xs font-medium", DELTA_TONE_CLASS[d.tone])}>{d.text} vs período</span>}
          </span>
        </div>
        <span className="text-xs text-muted-foreground">{formatPeriodShort(widget.inicio, widget.fim)}</span>
      </div>
      {vals.length === 0 ? (
        <p className="py-6 text-center text-xs text-muted-foreground">Nenhum dia com valor para {m.rotulo} no período.</p>
      ) : (
        <svg viewBox={`0 0 ${W} ${H}`} className="h-40 w-full overflow-visible" role="img" aria-label={`${m.rotulo} por dia; período ${format(avg, m.tipo, widget.moeda)}`}>
          {avg != null && (
            <>
              <line x1={0} x2={W} y1={y(avg)} y2={y(avg)} className="stroke-muted-foreground" strokeDasharray="4 4" />
              <text x={4} y={y(avg) - 6} className="fill-muted-foreground text-2xs">
                período {format(avg, m.tipo, widget.moeda)}
              </text>
            </>
          )}
          <path d={path} className="fill-none stroke-primary-label" strokeWidth={2} />
          {pts.map((p) =>
            p.v == null ? null : (
              <circle key={p.dia} cx={x(p.i)} cy={y(p.v)} r={p === last ? 4 : 2.5} className="fill-primary-label">
                <title>{`${ddmm(p.dia)}: ${format(p.v, m.tipo, widget.moeda)}`}</title>
              </circle>
            ),
          )}
          <line x1={0} x2={W} y1={H} y2={H} className="stroke-border" />
        </svg>
      )}
      <div className="flex justify-between text-2xs text-muted-foreground">
        <span>{pts[0] && ddmm(pts[0].dia)}</span>
        <span>{pts.length > 2 && ddmm(pts[Math.floor((pts.length - 1) / 2)].dia)}</span>
        <span>{pts.length > 1 && ddmm(pts[pts.length - 1].dia)}</span>
      </div>
    </div>
  );
}

function Panel({ widget }: { widget: ChatSeriesWidgetData }) {
  const { format, locale } = useChatValueFormat();
  return (
    <div className="grid divide-x divide-border" style={{ gridTemplateColumns: `repeat(${widget.metricas.length}, minmax(0, 1fr))` }}>
      {widget.metricas.map((m) => {
        const d = metricDelta(widget.periodo[m.campo], widget.anterior[m.campo], m.tipo, m.melhor, locale);
        const vals = widget.pontos.map((p) => (typeof p[m.campo] === "number" ? (p[m.campo] as number) : null));
        const max = Math.max(...vals.map((v) => v ?? 0)) || 1;
        return (
          <div key={m.campo} className="flex min-w-0 flex-col gap-0.5 p-3">
            <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">{m.rotulo}</span>
            <span className="truncate text-lg font-semibold tabular-nums text-foreground">{format(widget.periodo[m.campo], m.tipo, widget.moeda)}</span>
            <span className={cn("text-2xs tabular-nums", d ? DELTA_TONE_CLASS[d.tone] : "text-muted-foreground")}>{d ? `${d.text} vs anterior` : "sem período anterior"}</span>
            <div className="mt-2 flex h-9 items-end gap-px" aria-hidden>
              {vals.map((v, i) => (
                <div
                  key={widget.pontos[i].dia}
                  title={`${ddmm(widget.pontos[i].dia)}: ${format(v, m.tipo, widget.moeda)}`}
                  className={cn("flex-1 rounded-t-sm", v == null ? "bg-surface-2" : d?.tone === "worse" ? "bg-warning" : "bg-primary-label")}
                  style={{ height: v == null ? "2px" : `${Math.max(4, (v / max) * 100)}%` }}
                />
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}
