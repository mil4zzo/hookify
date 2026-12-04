"use client";

import { getAppLocale } from "@/lib/i18n/locale";
import { StatePanel } from "@/components/common/States";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { showError, showInfo, showSuccess } from "@/lib/utils/toast";
import { useTranslations } from "next-intl";
import { IconCopy, IconLink, IconLoader2, IconShare2, IconX } from "@tabler/icons-react";
import { AppDialog } from "@/components/common/AppDialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ThumbnailImage } from "@/components/common/ThumbnailImage";
import { getAdThumbnail } from "@/lib/utils/thumbnailFallback";
import { cn } from "@/lib/utils/cn";
import { api } from "@/lib/api/endpoints";
import { availableShareHighlightOptions, buildShareAverages, buildShareMetricsFromRow } from "@/lib/share/buildShareItem";
import { MAX_HIGHLIGHT_METRICS, MAX_SHARE_ITEMS, buildShareUrl } from "@/lib/share/types";
import { extractErrorDetail } from "@/lib/share/errorMessage";
import type { ShareMetricKey } from "@/lib/share/types";
import { useFormatCurrency } from "@/lib/utils/currency";
import { useSettings } from "@/lib/store/settings";
import type { RankingsItem } from "@/lib/api/schemas";
import type { ManagerAverages } from "@/lib/metrics";
import type { LeadEconomicsByPack } from "@/lib/utils/leadEconomics";

/** Sempre disponíveis, e o par que o gestor mais compartilha. */
const DEFAULT_HIGHLIGHTS: ShareMetricKey[] = ["spend", "ctr"];

export interface ShareCreateDialogProps {
  isOpen: boolean;
  onClose: () => void;
  /** Criativos que virarão slides, na ordem de exibição (seleção ou preset). */
  rows: RankingsItem[];
  dateStart: string;
  dateStop: string;
  actionType: string;
  mqlLeadscoreMin: number | null;
  /** Economia do lead por pack (D27): teto e margem de cada criativo entram no snapshot. */
  leadEconomicsByPack?: LeadEconomicsByPack | null;
  /** Médias do conjunto — congeladas no snapshot para colorir o viewer público. */
  averages?: ManagerAverages | null;
  /**
   * Packs selecionados. Sem eles o backend procura os anúncios sempre no silo de
   * quem pediu — num pack COMPARTILHADO eles estão no silo do dono, e o convidado
   * receberia "criativos não encontrados na sua conta".
   */
  packIds?: string[];
}

function formatDatePt(iso: string): string {
  if (!iso) return "";
  const d = new Date(`${iso.slice(0, 10)}T00:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(getAppLocale());
}

/**
 * Dialog de criação de link compartilhável (aba Criativos). O usuário revisa a
 * lista (pode remover itens), gera o link e copia. As métricas enviadas são o
 * snapshot da própria linha do Manager (mesmos valores do modal de detalhamento);
 * a mídia é resolvida no backend na criação.
 */
export function ShareCreateDialog({ isOpen, onClose, rows, dateStart, dateStop, actionType, mqlLeadscoreMin, leadEconomicsByPack, averages, packIds }: ShareCreateDialogProps) {
  const t = useTranslations("manager.shareDialog");
  const formatCurrency = useFormatCurrency();
  const { settings } = useSettings();

  const [items, setItems] = useState<RankingsItem[]>([]);
  const [highlights, setHighlights] = useState<ShareMetricKey[]>(DEFAULT_HIGHLIGHTS);
  const [isCreating, setIsCreating] = useState(false);
  const [result, setResult] = useState<{ token: string; expires_at: string } | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    if (rows.length > MAX_SHARE_ITEMS) {
      showInfo(t("maxItems", { max: MAX_SHARE_ITEMS }));
    }
    setItems(rows.filter((r) => !!r.ad_name).slice(0, MAX_SHARE_ITEMS));
    setHighlights(DEFAULT_HIGHLIGHTS);
    setResult(null);
    setIsCreating(false);
    // `t` fora das dependências de propósito: trocar o idioma com o diálogo aberto não pode reiniciar a lista.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, rows]);

  /** Seleção circular: cheio + nova escolha descarta a mais antiga (sem beco sem saída). */
  const toggleHighlight = useCallback((key: ShareMetricKey) => {
    setHighlights((prev) => {
      if (prev.includes(key)) return prev.filter((k) => k !== key);
      if (prev.length < MAX_HIGHLIGHT_METRICS) return [...prev, key];
      return [...prev.slice(1), key];
    });
  }, []);

  // O snapshot de cada criativo, uma vez: vai no payload e decide os destaques oferecidos.
  const itemsMetrics = useMemo(
    () => items.map((row) => buildShareMetricsFromRow(row, { actionType, mqlLeadscoreMin, leadEconomicsByPack })),
    [items, actionType, mqlLeadscoreMin, leadEconomicsByPack],
  );
  const highlightOptions = useMemo(() => availableShareHighlightOptions(itemsMetrics), [itemsMetrics]);

  const shareUrl = result ? buildShareUrl(result.token) : null;

  const handleRemove = useCallback((adName: string) => {
    setItems((prev) => prev.filter((r) => r.ad_name !== adName));
  }, []);

  const handleCopy = useCallback(async () => {
    if (!shareUrl) return;
    try {
      await navigator.clipboard.writeText(shareUrl);
      showSuccess(t("copied"), { description: t("copiedHint") });
    } catch {
      showError(t("copyFailed"), { description: t("copyFailedHint") });
    }
  }, [shareUrl, t]);

  const handleCreate = useCallback(async () => {
    if (items.length === 0 || isCreating) return;
    setIsCreating(true);
    try {
      const payload = {
        date_start: dateStart,
        date_stop: dateStop,
        currency: settings.currency ?? null,
        items: items.map((row, index) => ({
          ad_name: String(row.ad_name),
          metrics: itemsMetrics[index],
        })),
        averages: buildShareAverages(averages),
        // Destaque que deixou de ser oferecido (o criativo com teto saiu da lista) não vai.
        highlight_metrics: highlights.filter((key) => highlightOptions.some((option) => option.key === key)),
        pack_ids: packIds ?? [],
      };
      const res = await api.shares.create(payload);
      setResult({ token: res.token, expires_at: res.expires_at });
    } catch (error) {
      showError(t("createFailed"), { description: extractErrorDetail(error) });
    } finally {
      setIsCreating(false);
    }
  }, [items, itemsMetrics, highlightOptions, isCreating, dateStart, dateStop, settings.currency, averages, highlights, packIds, t]);

  return (
    <AppDialog isOpen={isOpen} onClose={onClose} title={t("title")} size="lg" padding="md">
      <div className="flex flex-col gap-4">
        <p className="text-sm text-muted-foreground">
          {t.rich("intro", {
            count: items.length,
            start: formatDatePt(dateStart),
            end: formatDatePt(dateStop),
            b: (chunks) => <span className="font-medium text-foreground">{chunks}</span>,
          })}
        </p>

        <div className="max-h-72 divide-y divide-border overflow-y-auto rounded-md border border-border bg-background">
          {items.map((row) => (
            <div key={row.ad_name} className="flex items-center gap-3 px-2.5 py-1.5">
              <ThumbnailImage src={getAdThumbnail(row)} size="sm" />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">{row.ad_name}</p>
                <p className="text-xs text-muted-foreground">
                  {formatCurrency(Number(row.spend || 0))}
                  {Number.isFinite(row.ctr) ? ` · CTR ${(Number(row.ctr) * 100).toFixed(2)}%` : ""}
                </p>
              </div>
              {!result && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-auto px-1.5 py-1 text-muted-foreground"
                  aria-label={t("removeAria", { name: String(row.ad_name) })}
                  disabled={isCreating}
                  onClick={() => handleRemove(String(row.ad_name))}
                >
                  <IconX className="h-3.5 w-3.5" />
                </Button>
              )}
            </div>
          ))}
          {items.length === 0 && (
            <StatePanel kind="empty" density="compact" message={t("empty")} />
          )}
        </div>

        {!result && (
          <div className="space-y-2">
            <div className="flex items-baseline justify-between gap-2">
              <p className="text-sm font-medium">{t("highlights")}</p>
              <p className="text-xs text-muted-foreground">{t("highlightsHint", { count: highlights.length, max: MAX_HIGHLIGHT_METRICS })}</p>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {highlightOptions.map((option) => {
                const isSelected = highlights.includes(option.key);
                return (
                  <button
                    key={option.key}
                    type="button"
                    aria-pressed={isSelected}
                    disabled={isCreating}
                    onClick={() => toggleHighlight(option.key)}
                    className={cn(
                      "rounded-full border px-2.5 py-1 text-xs transition-colors",
                      isSelected
                        ? "border-primary state-pressed text-white"
                        : "border-border bg-surface-2 text-muted-foreground hover:bg-accent hover:text-foreground",
                    )}
                  >
                    {option.label}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {result && shareUrl ? (
          <div className="space-y-2 rounded-md border border-success-30 bg-success-10 p-3">
            <div className="flex items-center gap-1.5 text-sm font-medium text-success">
              <IconLink className="h-4 w-4" />
              {t("linkReady", { date: formatDatePt(result.expires_at) })}
            </div>
            <div className="flex items-center gap-2">
              <Input readOnly value={shareUrl} size="sm" className="font-mono text-xs" onFocus={(e) => e.currentTarget.select()} />
              <Button size="sm" className="gap-1.5" onClick={handleCopy}>
                <IconCopy className="h-3.5 w-3.5" />
                {t("copy")}
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">{t("cdnNote")}</p>
          </div>
        ) : (
          <div className="flex items-center justify-end gap-2">
            <Button variant="outline" size="sm" disabled={isCreating} onClick={onClose}>
              {t("cancel")}
            </Button>
            <Button size="sm" className="gap-1.5" disabled={items.length === 0 || isCreating} onClick={handleCreate}>
              {isCreating ? <IconLoader2 className="h-3.5 w-3.5 animate-spin" /> : <IconShare2 className="h-3.5 w-3.5" />}
              {isCreating ? t("generating") : t("generate")}
            </Button>
          </div>
        )}
      </div>
    </AppDialog>
  );
}
