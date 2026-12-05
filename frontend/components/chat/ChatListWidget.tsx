"use client";

import type { ChatListWidget as ChatListWidgetData } from "@/lib/api/schemas";
import { cn } from "@/lib/utils/cn";
import { ChatAdThumb, WidgetCard, WidgetFooter, useChatValueFormat } from "./widgets/shared";

/**
 * A lista que a ferramenta devolveu (list_ads, get_lead_economics), desenhada pela tela: o
 * número aqui é o que veio do banco, o modelo não redigita.
 * - ranking (padrão): posição, miniatura que toca o vídeo, o número da ordem grande à direita
 *   e as outras colunas em pastilhas embaixo do nome;
 * - barras: a métrica da ordem em barras, com a média do período marcada.
 * Embaixo, "Ver no Manager" abre a mesma lista (mesmos packs, período, evento e filtros).
 */
export function ChatListWidget({ widget }: { widget: ChatListWidgetData }) {
  const { format, locale } = useChatValueFormat();
  const shown = widget.linhas.length;
  const total = widget.total ?? shown;
  const highlight = widget.colunas.find((c) => c.campo === widget.destaque) ?? widget.colunas[0];
  const chips = widget.colunas.filter((c) => c !== highlight);
  // Coluna de miniatura só quando as linhas são anúncios (agrupado por campanha, não há vídeo).
  const withThumbs = widget.linhas.some((r) => typeof r.ad_id === "string" || typeof r.thumb === "string");
  const label = total > shown ? `Ver os ${total.toLocaleString(locale)} no Manager` : "Ver no Manager";

  return (
    <WidgetCard>
      {shown === 0 ? (
        <p className="px-3 py-4 text-xs text-muted-foreground">Nenhum anúncio passou no filtro.</p>
      ) : widget.formato === "barras" && highlight ? (
        <Bars widget={widget} campo={highlight.campo} rotulo={highlight.rotulo} tipo={highlight.tipo} format={format} />
      ) : (
        <ol>
          {widget.linhas.map((row, i) => {
            const nome = String(row.nome ?? "");
            const adId = typeof row.ad_id === "string" ? row.ad_id : undefined;
            const thumb = typeof row.thumb === "string" ? row.thumb : undefined;
            return (
              <li key={`${nome}-${i}`} className="flex items-center gap-3 border-b border-border px-3 py-2 last:border-b-0">
                <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-surface-2 text-2xs font-semibold tabular-nums text-muted-foreground">
                  {i + 1}
                </span>
                {withThumbs && <ChatAdThumb ad={{ nome, ad_id: adId, thumb }} widget={widget} className="w-9 rounded-sm" />}
                <div className="flex min-w-0 flex-1 flex-col gap-1">
                  <span className="truncate text-xs font-medium text-foreground" title={nome}>
                    {nome}
                  </span>
                  {chips.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {chips.map((c) => (
                        <span key={c.campo} className="whitespace-nowrap rounded-sm bg-surface-2 px-1.5 py-0.5 text-2xs text-muted-foreground">
                          {c.rotulo} <span className="font-medium tabular-nums text-foreground">{format(row[c.campo], c.tipo, row.moeda as string)}</span>
                        </span>
                      ))}
                    </div>
                  )}
                </div>
                {highlight && (
                  <div className="flex shrink-0 flex-col items-end">
                    <span className="text-lg font-semibold tabular-nums text-foreground">{format(row[highlight.campo], highlight.tipo, row.moeda as string)}</span>
                    <span className="text-2xs uppercase tracking-wide text-muted-foreground">{highlight.rotulo}</span>
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {widget.aviso && <p className="border-t border-border px-3 py-2 text-xs text-muted-foreground">{widget.aviso}</p>}
      <WidgetFooter actions={[{ label, href: widget.ver_no_manager }]} />
    </WidgetCard>
  );
}

function Bars({
  widget,
  campo,
  rotulo,
  tipo,
  format,
}: {
  widget: ChatListWidgetData;
  campo: string;
  rotulo: string;
  tipo: "money" | "percent" | "number";
  format: ReturnType<typeof useChatValueFormat>["format"];
}) {
  const values = widget.linhas.map((r) => (typeof r[campo] === "number" ? (r[campo] as number) : null));
  const media = widget.media ?? null;
  const max = Math.max(...values.map((v) => v ?? 0), media ?? 0) || 1;
  const pct = (v: number) => `${Math.max(0, (v / max) * 100)}%`;
  const moeda = widget.linhas[0]?.moeda as string | undefined;
  // Pior que a média (pelo lado da métrica) fica em alerta; sem lado (gasto), tudo neutro.
  const worse = (v: number) => media != null && widget.melhor != null && (widget.melhor === "menor" ? v > media : v < media);

  return (
    <div className="flex flex-col gap-3 p-3">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">{rotulo}</span>
        {media != null && <span className="text-xs text-muted-foreground">média do período {format(media, tipo, moeda)}</span>}
      </div>
      {widget.linhas.map((row, i) => {
        const v = values[i];
        const nome = String(row.nome ?? "");
        return (
          <div key={`${nome}-${i}`} className="flex flex-col gap-1">
            <div className="flex items-baseline justify-between gap-3 text-xs">
              <span className="truncate text-foreground" title={nome}>
                {nome}
              </span>
              <span className="shrink-0 font-semibold tabular-nums text-foreground">{format(v, tipo, row.moeda as string)}</span>
            </div>
            <div className="relative h-2.5 rounded-sm bg-surface-2">
              {v != null && <div className={cn("h-full rounded-sm", worse(v) ? "bg-warning" : "bg-primary-label")} style={{ width: pct(v) }} />}
              {media != null && <div aria-hidden className="absolute -inset-y-1 w-0.5 bg-foreground" style={{ left: pct(media) }} />}
            </div>
          </div>
        );
      })}
    </div>
  );
}
