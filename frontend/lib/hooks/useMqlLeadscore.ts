"use client";

import { useMemo } from "react";
import { usePackJudgment } from "./usePackJudgment";
import { normalizeMqlLeadscoreMin } from "@/lib/judgment/resolveJudgment";
import type { MqlCutByPack } from "@/lib/utils/mqlMetrics";

interface UseMqlLeadscoreReturn {
  /**
   * Corte EFETIVO para julgamento, resolvido contra os packs selecionados.
   * Alimenta contagem de MQL, CPMQL, G.O.L.D. e diagnóstico.
   *
   * `null` = NÃO DEFINIDO (pack sem corte, ou packs que discordam). Quem consome
   * precisa exibir indisponível — nunca tratar como 0, que contaria todo lead
   * como MQL e derrubaria o CPMQL para um número excelente e falso.
   */
  mqlLeadscoreMin: number | null;
  /** Packs selecionados discordam entre si neste campo. */
  divergent: boolean;
  isLoading: boolean;
}

/**
 * O corte vive no pack (migration 110) — não há padrão de conta para editar aqui.
 * Quem edita é `useJudgmentEditor`, que escreve no pack.
 */
export function useMqlLeadscore(): UseMqlLeadscoreReturn {
  const judgment = usePackJudgment();

  return {
    mqlLeadscoreMin: judgment.mqlLeadscoreMin,
    divergent: judgment.divergent.mqlLeadscoreMin,
    isLoading: judgment.isLoading,
  };
}

/**
 * Corte de MQL de cada pack SELECIONADO, para o Manager carimbar em cada linha o corte
 * dos packs dela (`resolveRowMqlCut`). Referência estável enquanto os cortes não mudam:
 * as linhas são recarimbadas (e as células redesenhadas) só quando um corte muda.
 */
export function useMqlCutByPack(): MqlCutByPack {
  const { selectedPacks } = usePackJudgment();
  const contentKey = JSON.stringify(selectedPacks.map((pack) => [pack.id, normalizeMqlLeadscoreMin(pack.mql_leadscore_min)]));
  return useMemo(() => Object.fromEntries(JSON.parse(contentKey) as [string, number | null][]), [contentKey]);
}
