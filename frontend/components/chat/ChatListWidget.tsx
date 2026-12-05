"use client";

import Link from "next/link";
import type { Route } from "next";
import { IconExternalLink } from "@tabler/icons-react";

import { ScrollRegion } from "@/components/common/ScrollRegion";
import { Button } from "@/components/ui/button";
import type { ChatListWidget as ChatListWidgetData } from "@/lib/api/schemas";
import { isAllowedHref } from "@/lib/chat/format";
import { getLocaleForFormatting, useFormatCurrency } from "@/lib/utils/currency";

/**
 * A lista que a ferramenta devolveu (list_ads, get_lead_economics), desenhada pela tela: o
 * número aqui é o que veio do banco, o modelo não redigita. Embaixo, "Ver no Manager" abre a
 * mesma lista (mesmos packs, período, evento e filtros) em outra aba.
 */
export function ChatListWidget({ widget }: { widget: ChatListWidgetData }) {
  const formatCurrency = useFormatCurrency();
  const locale = getLocaleForFormatting();
  const shown = widget.linhas.length;
  const total = widget.total ?? shown;

  const format = (value: unknown, tipo: string, moeda: unknown): string => {
    if (typeof value !== "number" || !Number.isFinite(value)) return "—";
    if (tipo === "money") return formatCurrency(value, typeof moeda === "string" ? moeda : undefined);
    if (tipo === "percent") return `${value.toLocaleString(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;
    return value.toLocaleString(locale, { maximumFractionDigits: 2 });
  };

  return (
    <div className="my-2 overflow-hidden rounded-lg border border-border bg-card">
      {shown === 0 ? (
        <p className="px-3 py-4 text-xs text-muted-foreground">Nenhum anúncio passou no filtro.</p>
      ) : (
        <ScrollRegion axis="x" className="w-full">
          <table className="w-full border-collapse text-xs tabular-nums">
            <thead>
              <tr className="border-b border-border">
                <th className="px-3 py-2 text-left text-2xs font-medium uppercase tracking-wide text-muted-foreground">Anúncio</th>
                {widget.colunas.map((c) => (
                  <th key={c.campo} className="whitespace-nowrap px-3 py-2 text-right text-2xs font-medium uppercase tracking-wide text-muted-foreground">
                    {c.rotulo}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="[&>tr:last-child]:border-b-0">
              {widget.linhas.map((row, i) => (
                <tr key={`${String(row.nome)}-${i}`} className="border-b border-border">
                  <td className="max-w-xs truncate px-3 py-2 text-foreground" title={String(row.nome ?? "")}>
                    {String(row.nome ?? "")}
                  </td>
                  {widget.colunas.map((c) => (
                    <td key={c.campo} className="whitespace-nowrap px-3 py-2 text-right text-foreground">
                      {format(row[c.campo], c.tipo, row.moeda)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollRegion>
      )}
      <div className="flex items-center justify-between gap-3 border-t border-border px-3 py-2">
        <span className="text-xs text-muted-foreground">
          {total > shown ? `Mostrando ${shown} de ${total.toLocaleString(locale)}` : `${total.toLocaleString(locale)} no total`}
          {widget.aviso && <span className="block">{widget.aviso}</span>}
        </span>
        {widget.ver_no_manager && isAllowedHref(widget.ver_no_manager) && (
          <Button asChild variant="outline" size="sm">
            {/* Outra aba: a conversa fica onde está. */}
            <Link href={widget.ver_no_manager as Route} target="_blank" rel="noopener noreferrer">
              Ver no Manager
              <IconExternalLink />
            </Link>
          </Button>
        )}
      </div>
    </div>
  );
}
