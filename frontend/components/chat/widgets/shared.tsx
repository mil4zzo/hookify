"use client";

import { Fragment, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import type { Route } from "next";
import { IconExternalLink } from "@tabler/icons-react";

import { AdPlayArea } from "@/components/common/AdPlayArea";
import { AppDialog } from "@/components/common/AppDialog";
import { Button } from "@/components/ui/button";
import type { ChatWidget, RankingsItem } from "@/lib/api/schemas";
import { isAllowedHref } from "@/lib/chat/format";
import type { ChatValueType, DeltaTone } from "@/lib/chat/widgets";
import { cn } from "@/lib/utils/cn";
import { getLocaleForFormatting, useFormatCurrency } from "@/lib/utils/currency";

// O modal de detalhes é pesado e só abre no clique: fora do pacote do chat até lá.
const AdDetailsDialog = dynamic(() => import("@/components/ads/AdDetailsDialog").then((m) => m.AdDetailsDialog), { ssr: false });

/** Valor como a tela do chat mostra: moeda da linha, % com 1 casa, contagem inteira. */
export function useChatValueFormat() {
  const formatCurrency = useFormatCurrency();
  const locale = getLocaleForFormatting();
  return {
    locale,
    format: (value: unknown, tipo: ChatValueType, moeda?: string | null): string => {
      if (typeof value !== "number" || !Number.isFinite(value)) return "—";
      if (tipo === "money") return formatCurrency(value, moeda ?? undefined);
      if (tipo === "percent") return `${value.toLocaleString(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;
      return value.toLocaleString(locale, { maximumFractionDigits: 2 });
    },
  };
}

export const DELTA_TONE_CLASS: Record<DeltaTone, string> = {
  better: "text-success-label",
  worse: "text-destructive-label",
  neutral: "text-muted-foreground",
};

/** Moldura de todo widget: cartão no nível 1, borda do tema. */
export function WidgetCard({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn("my-2 overflow-hidden rounded-lg border border-border bg-card", className)}>{children}</div>;
}

type FooterAction = { label: string; href?: string; onClick?: () => void };

/**
 * Rodapé com cara de link (decisão do idealizador, 05/12): faixa da largura do cartão, texto
 * na cor de link. Dois atalhos dividem a faixa ao meio. "Ver no Manager" abre outra aba.
 */
export function WidgetFooter({ actions }: { actions: FooterAction[] }) {
  const shown = actions.filter((a) => a.onClick || (a.href && isAllowedHref(a.href)));
  if (shown.length === 0) return null;
  return (
    <div className="flex divide-x divide-border border-t border-border">
      {shown.map((a) => (
        <Fragment key={a.label}>
          {a.href ? (
            <Button asChild variant="link" className="flex-1 rounded-none text-xs text-primary-label">
              <Link href={a.href as Route} target="_blank" rel="noopener noreferrer">
                {a.label}
                <IconExternalLink />
              </Link>
            </Button>
          ) : (
            <Button type="button" variant="link" className="flex-1 rounded-none text-xs text-primary-label" onClick={a.onClick}>
              {a.label}
            </Button>
          )}
        </Fragment>
      ))}
    </div>
  );
}

export type ChatAdRef = { nome: string; ad_id?: string; thumb?: string };

/** O modal de detalhes do anúncio (aba do vídeo), nos packs, evento e período da conversa. */
export function ChatAdDialog({ ad, widget, open, onClose }: { ad: ChatAdRef; widget: ChatWidget; open: boolean; onClose: () => void }) {
  if (!open || !ad.ad_id) return null;
  // Linha mínima, como as outras telas que abrem o modal fora do Manager.
  const row = { ad_id: ad.ad_id, ad_name: ad.nome, group_key: ad.nome, thumbnail: ad.thumb ?? null } as unknown as RankingsItem;
  return (
    <AppDialog
      isOpen
      onClose={onClose}
      title="Detalhes do anúncio"
      size="5xl"
      padding="md"
      className="flex h-[90dvh] min-h-0 flex-col overflow-hidden"
      bodyClassName="flex min-h-0 flex-1 flex-col"
    >
      <AdDetailsDialog ad={row} groupByAdName dateStart={widget.inicio} dateStop={widget.fim} actionType={widget.evento} packIds={widget.packs ?? []} initialTab="video" />
    </AppDialog>
  );
}

/** Miniatura com play: o clique abre o vídeo (modal de detalhes). Sem variação achada, só a imagem. */
export function ChatAdThumb({ ad, widget, className }: { ad: ChatAdRef; widget: ChatWidget; className?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <AdPlayArea
        thumbnailUrl={ad.thumb}
        alt={ad.nome}
        aspectRatio="9:16"
        className={className}
        disablePlay={!ad.ad_id}
        alwaysShowPlay
        playButtonSize={22}
        onPlayClick={() => setOpen(true)}
      />
      <ChatAdDialog ad={ad} widget={widget} open={open} onClose={() => setOpen(false)} />
    </>
  );
}
