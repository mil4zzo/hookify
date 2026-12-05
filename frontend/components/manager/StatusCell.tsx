"use client";

import { useTranslations } from "next-intl";
import React, { useMemo } from "react";
import { Badge } from "@/components/ui/badge";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { formatLocaleDate } from "@/lib/i18n/locale";
import { ToggleSwitch } from "@/components/common/ToggleSwitch";
import { isTerminalEntityStatus, useAdStatusControl, type AdEntityType } from "@/lib/hooks/useAdStatusControl";
import { RankingsItem } from "@/lib/api/schemas";

interface StatusCellProps {
  original: RankingsItem;
  currentTab: "individual" | "por-anuncio" | "por-conjunto" | "por-campanha";
  /** Packs do contexto — habilita escrita em pack COMPARTILHADO (silo do dono). */
  packIds?: string[];
}

export function StatusCell({ original, currentTab, packIds }: StatusCellProps) {
  const t = useTranslations("manager.status");
  const effectiveStatus = (original as any)?.effective_status;
  const statusResolved = (original as any)?.status_resolved;

  // Determinar entityType e entityId baseado na aba atual
  const { entityType, entityId } = useMemo(() => {
    if (currentTab === "individual") {
      const adId = String((original as any)?.ad_id || "").trim();
      return { entityType: "ad" as AdEntityType, entityId: adId };
    }
    if (currentTab === "por-conjunto") {
      const adsetId = String((original as any)?.adset_id || "").trim();
      return { entityType: "adset" as AdEntityType, entityId: adsetId };
    }
    if (currentTab === "por-campanha") {
      const campaignId = String((original as any)?.campaign_id || "").trim();
      return { entityType: "campaign" as AdEntityType, entityId: campaignId };
    }
    // Para "por-anuncio" (groupByAdNameEffective), nÃ£o hÃ¡ um ID Ãºnico, retornar null
    return { entityType: "ad" as AdEntityType, entityId: "" };
  }, [currentTab, original]);

  const { isLoading, isPaused, toggleStatus } = useAdStatusControl({
    entityType,
    entityId,
    currentStatus: effectiveStatus,
    packIds,
  });

  // Hooks sempre ANTES dos early returns: status_resolved muda false→true na refetch e,
  // com hook depois do return condicional, o React lança "Rendered more hooks than during
  // the previous render" (crash intermitente da célula).
  const label = useMemo(() => t("toggle", { action: isPaused ? "activate" : "pause", kind: entityType }), [t, entityType, isPaused]);

  // Ads arquivados/deletados na Meta: o gasto histórico permanece no pack (paridade
  // com o Gerenciador), mas não há ação possível — badge no lugar do toggle.
  // Encerrado (201): a Meta ainda diz ACTIVE, mas a data final do conjunto/campanha
  // passou. Ativar não faz nada (já está ativo) — o caminho é estender a data no Meta,
  // por isso selo no lugar do toggle, com a data e o que fazer.
  if (String(effectiveStatus || "").toUpperCase() === "ENDED") {
    const endedAt = (original as any)?.ended_at as string | null | undefined;
    const date = endedAt ? formatLocaleDate(endedAt, { day: "2-digit", month: "2-digit" }) : "";
    return (
      <div className="flex items-center justify-center w-full" onClick={(e) => e.stopPropagation()}>
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <Badge variant="outline" className="rounded-sm px-1 py-0 text-2xs font-medium text-muted-foreground cursor-help whitespace-nowrap">
                {t("ended", { date })}
              </Badge>
            </TooltipTrigger>
            <TooltipContent side="bottom">
              <p className="text-xs max-w-xs">{t("endedTooltip", { date, kind: entityType })}</p>
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      </div>
    );
  }

  if (isTerminalEntityStatus(effectiveStatus)) {
    return (
      <div className="flex items-center justify-center w-full" onClick={(e) => e.stopPropagation()}>
        <Badge variant="outline" className="rounded-sm px-1 py-0 text-2xs font-medium text-muted-foreground">
          {String(effectiveStatus).toUpperCase() === "DELETED" ? t("deleted") : t("archived")}
        </Badge>
      </div>
    );
  }

  if (statusResolved === false) {
    return (
      <div className="flex items-center justify-center w-full text-muted-foreground" onClick={(e) => e.stopPropagation()}>
        —
      </div>
    );
  }

  // Se não houver entityId válido (ex: grupo por nome), não mostrar o switch
  if (!entityId || !entityId.trim()) {
    return (
      <div className="flex items-center justify-center w-full" onClick={(e) => e.stopPropagation()}>
        —
      </div>
    );
  }

  const handleCheckedChange = async () => {
    if (isLoading) return;
    await toggleStatus();
  };

  return (
    <div className="flex items-center justify-center w-full" onClick={(e) => e.stopPropagation()}>
      <ToggleSwitch id={`status-${entityType}-${entityId}`} variant="minimal" checked={!isPaused} onCheckedChange={handleCheckedChange} disabled={isLoading} ariaLabel={label} />
    </div>
  );
}
