"use client";

import { useState } from "react";

import type { ChatAdsWidget as ChatAdsWidgetData } from "@/lib/api/schemas";
import { bestIndexes, metricDelta } from "@/lib/chat/widgets";
import { cn } from "@/lib/utils/cn";
import { ChatAdDialog, ChatAdThumb, DELTA_TONE_CLASS, WidgetCard, WidgetFooter, useChatValueFormat } from "./shared";

/**
 * show_ads: com 1 anúncio, a FICHA (vídeo em pé à esquerda, seis números à direita contra o
 * período inteiro); com 2 ou 3, a COMPARAÇÃO lado a lado, com o melhor de cada linha marcado.
 */
export function ChatAdsWidget({ widget }: { widget: ChatAdsWidgetData }) {
  return widget.anuncios.length === 1 ? <Ficha widget={widget} /> : <Comparacao widget={widget} />;
}

function Ficha({ widget }: { widget: ChatAdsWidgetData }) {
  const { format, locale } = useChatValueFormat();
  const [open, setOpen] = useState(false);
  const ad = widget.anuncios[0];
  const ref = { nome: ad.nome, ad_id: ad.ad_id, thumb: ad.thumb };
  const moeda = ad.moeda ?? widget.moeda;

  return (
    <WidgetCard>
      <div className="flex gap-3 p-3">
        <ChatAdThumb ad={ref} widget={widget} className="w-24 rounded-md" />
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          <div className="flex flex-col gap-1">
            <span className="text-sm font-semibold leading-snug text-foreground">{ad.nome}</span>
            <div className="flex flex-wrap gap-1">
              {ad.ativo != null && (
                <span className={cn("rounded-sm px-1.5 py-0.5 text-2xs", ad.ativo ? "bg-success-10 text-success-label" : "bg-surface-2 text-muted-foreground")}>
                  {ad.ativo ? "Ativo" : "Pausado"}
                </span>
              )}
              {ad.tipo_midia && (
                <span className="rounded-sm bg-surface-2 px-1.5 py-0.5 text-2xs text-muted-foreground">{ad.tipo_midia === "video" ? "Vídeo" : "Imagem"}</span>
              )}
            </div>
          </div>
          <dl className="grid grid-cols-3 gap-x-2 gap-y-3">
            {widget.metricas.map((m) => {
              const d = metricDelta(ad.valores[m.campo], widget.media[m.campo], m.tipo, m.melhor, locale);
              return (
                <div key={m.campo} className="flex min-w-0 flex-col">
                  <dt className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">{m.rotulo}</dt>
                  <dd className="text-sm font-semibold tabular-nums text-foreground">{format(ad.valores[m.campo], m.tipo, moeda)}</dd>
                  {d && <dd className={cn("text-2xs tabular-nums", DELTA_TONE_CLASS[d.tone])}>{d.text} vs período</dd>}
                </div>
              );
            })}
          </dl>
        </div>
      </div>
      <WidgetFooter
        actions={[
          ...(ad.ad_id ? [{ label: "Ver detalhes", onClick: () => setOpen(true) }] : []),
          { label: "Ver no Manager", href: widget.ver_no_manager },
        ]}
      />
      <ChatAdDialog ad={ref} widget={widget} open={open} onClose={() => setOpen(false)} />
    </WidgetCard>
  );
}

function Comparacao({ widget }: { widget: ChatAdsWidgetData }) {
  const { format } = useChatValueFormat();
  const ads = widget.anuncios;
  const cols = { gridTemplateColumns: `5.5rem repeat(${ads.length}, minmax(0, 1fr))` };
  const label = ads.length === 2 ? "Ver os dois no Manager" : `Ver os ${ads.length} no Manager`;

  return (
    <WidgetCard>
      <div className="grid gap-2 p-3" style={cols}>
        <span />
        {ads.map((a) => (
          <div key={a.nome} className="flex min-w-0 flex-col items-center gap-1 text-center">
            <ChatAdThumb ad={{ nome: a.nome, ad_id: a.ad_id, thumb: a.thumb }} widget={widget} className="w-14 rounded-sm" />
            <span className="w-full truncate text-xs font-medium text-foreground" title={a.nome}>
              {a.nome}
            </span>
          </div>
        ))}
      </div>
      {widget.metricas.map((m) => {
        const best = new Set(bestIndexes(ads.map((a) => a.valores[m.campo]), m.melhor));
        return (
          <div key={m.campo} className="grid items-center gap-2 border-t border-border px-3 py-2" style={cols}>
            <span className="text-2xs font-medium uppercase tracking-wide text-muted-foreground">{m.rotulo}</span>
            {ads.map((a, i) => (
              <span key={a.nome} className={cn("text-center text-xs tabular-nums", best.has(i) ? "font-semibold text-primary-label" : "text-foreground")}>
                {format(a.valores[m.campo], m.tipo, a.moeda ?? widget.moeda)}
              </span>
            ))}
          </div>
        );
      })}
      <WidgetFooter actions={[{ label, href: widget.ver_no_manager }]} />
    </WidgetCard>
  );
}
