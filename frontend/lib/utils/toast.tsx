import { translate } from "@/lib/i18n/translate";
import { toast } from "sonner";
import { AppError } from "./errors";
import { parseError } from "./errors";
import { IconMicrophone } from "@tabler/icons-react";
import React, { type ReactNode } from "react";
import { PausedToastCard, ProgressToastCard, StatusToastCard, type StatusToastVariant } from "@/components/common/ProgressToastCard";
import { MetaIcon } from "@/components/icons/MetaIcon";
import { GoogleSheetsIcon } from "@/components/icons/GoogleSheetsIcon";
import { useErrorCardsStore } from "@/lib/store/errorCards";

/** Duração dos toasts efêmeros. Alimenta o timer do sonner E a barra de contagem — uma fonte só, para não dessincronizar. */
const STATUS_TOAST_DURATION_MS: Record<StatusToastVariant, number> = {
  success: 4000,
  info: 4000,
  warning: 5000,
  // Erro nunca fecha sozinho: o usuário dispensa para garantir que leu. Carregando espera o resultado.
  error: Infinity,
  loading: Infinity,
};

const SONNER_EMIT: Record<StatusToastVariant, typeof toast.success> = {
  success: toast.success,
  error: toast.error,
  warning: toast.warning,
  info: toast.info,
  loading: toast.loading,
};

export interface StatusToastOptions {
  /** Id fixo: um toast com o mesmo id é SUBSTITUÍDO (carregando → pronto) e pode ser fechado por dismissToast(id). */
  id?: string;
  /** Linha secundária abaixo da mensagem. */
  description?: ReactNode;
  durationMs?: number;
  eyebrow?: string;
  icon?: ReactNode;
}

function makeToastId(prefix: string) {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}

/**
 * Único caminho de toast simples do app: card com o gradiente da variante e X de fechar.
 * `toast.*` cru do sonner sai cinza (globals.css força o fundo) e sem X — o checker do
 * design system barra o import fora deste arquivo.
 */
function emitStatusToast(variant: StatusToastVariant, message: ReactNode, options?: StatusToastOptions) {
  const toastId = options?.id ?? makeToastId(variant);
  const duration = options?.durationMs ?? STATUS_TOAST_DURATION_MS[variant];
  const card = (
    <StatusToastCard
      variant={variant}
      message={message}
      description={options?.description}
      eyebrow={options?.eyebrow}
      icon={options?.icon}
      countdownMs={Number.isFinite(duration) ? duration : undefined}
      onDismiss={variant === "loading" ? undefined : () => toast.dismiss(toastId)}
    />
  );
  SONNER_EMIT[variant](card, getToastCardOptions(toastId, duration, variant !== "loading"));
  return toastId;
}

export function showError(error: AppError | Error | string | unknown, options?: StatusToastOptions) {
  // Garantir que sempre temos um AppError com message string
  let appError: AppError;
  if (typeof error === "string") {
    // String crua (ex.: showError("Falha ao pausar")): tratar como a própria mensagem.
    // Sem isto, parseError(string) cai no ramo genérico e vira "Erro desconhecido",
    // engolindo a mensagem real que o callsite quis mostrar.
    appError = { message: error };
  } else if (error && typeof error === "object" && "message" in error && typeof error.message === "string") {
    // Já é um AppError válido
    appError = error as AppError;
  } else {
    // Parse para AppError
    appError = parseError(error);
  }

  // Garantir que message seja string (nunca renderizar objeto)
  const message = typeof appError.message === "string" ? appError.message : JSON.stringify(appError.message);
  return emitStatusToast("error", message, options);
}

/**
 * `ReactNode` e nao `string` para caber uma acao inline — o "Desfazer" do arrasto
 * de packs para pasta.
 */
export function showSuccess(message: ReactNode, options?: StatusToastOptions) {
  return emitStatusToast("success", message, options);
}

export function showInfo(message: ReactNode, options?: StatusToastOptions) {
  return emitStatusToast("info", message, options);
}

export function showWarning(message: ReactNode, options?: StatusToastOptions) {
  return emitStatusToast("warning", message, options);
}

/** Carregando (azul, sem X). Passe `id` e chame showSuccess/showError com o mesmo id para trocar pelo resultado. */
export function showLoading(message: ReactNode, options?: StatusToastOptions) {
  return emitStatusToast("loading", message, options);
}

/**
 * Mostra toast de cancelamento padronizado por processo (Meta, Sheets, Transcrição).
 *
 * Layout:
 * - Linha 1 (fina): "{packName}: Meta/Leadscore/Transcrição"
 * - Linha 2: ícone de warning + mensagem curta
 *   - Meta / Sheets: "Atualização cancelada."
 *   - Transcrição: "Transcrição cancelada."
 */
export function showProcessCancelledWarning(context: "meta" | "sheets" | "transcription", packName: string) {
  const label = context === "meta" ? "Meta" : context === "sheets" ? "Leadscore" : translate("utils.toast.transcription");
  const message = context === "transcription" ? translate("utils.toast.cancelledTranscription") : translate("utils.toast.cancelled");

  const { icon } = getTerminalContextMeta(context);
  emitStatusToast("warning", message, { eyebrow: packName ? `${packName}: ${label}` : label, icon });
}

/**
 * Aviso de sync de planilha que rodou inteiro e nao aplicou nada.
 *
 * POR QUE NAO E UM TOAST VERDE NEM UM CARD DE ERRO
 * ------------------------------------------------
 * Antes este caso caia no ramo de sucesso e o usuario lia "Planilha importada
 * com sucesso! Nenhuma atualizacao necessaria." — a frase mais tranquilizadora
 * possivel para o pior resultado possivel. Nao e erro (nada quebrou, nao ha o
 * que retentar), entao tambem nao vai para a pilha de cards de erro.
 *
 * Nao fecha sozinho: o ponto do aviso e ser lido. `empty` (planilha ainda sem
 * linha valida) e caso legitimo e sai como info efemera, nao como alarme.
 */
export function showSheetSyncOutcomeWarning(
  packName: string,
  message: string,
  outcome: "no_match" | "empty",
) {
  const { icon } = getTerminalContextMeta("sheets");
  const eyebrow = packName ? `${packName}: Leadscore` : "Leadscore";
  emitStatusToast(outcome === "empty" ? "info" : "warning", message, {
    eyebrow,
    icon,
    durationMs: outcome === "empty" ? undefined : Infinity,
  });
}

// Meta Ads: mapeamento status/stage -> índice 1-5 para "Etapa X de 5"
// Getters: o idioma é lido na hora do uso, não na carga do módulo.
const META_STAGE_TITLES: Record<string, string> = {
  get "1"() { return translate("utils.toast.metaStage1"); },
  get "2"() { return translate("utils.toast.metaStage2"); },
  get "3"() { return translate("utils.toast.metaStage3"); },
  get "4"() { return translate("utils.toast.metaStage4"); },
  get "5"() { return translate("utils.toast.metaStage5"); },
};

/** Retorna índice da etapa (1-5) e título a partir de status e details. */
export function getMetaStageInfo(status: string, details?: any): { stepIndex: number; title: string } {
  const stage = details?.stage || "";
  if (status === "meta_running" || status === "meta_completed") {
    return { stepIndex: 1, title: META_STAGE_TITLES["1"] };
  }
  if (status === "processing") {
    if (stage === "paginação" || stage === "STAGE_PAGINATION") return { stepIndex: 2, title: META_STAGE_TITLES["2"] };
    if (stage === "enriquecimento" || stage === "STAGE_ENRICHMENT") return { stepIndex: 3, title: META_STAGE_TITLES["3"] };
    if (stage === "formatação" || stage === "STAGE_FORMATTING") return { stepIndex: 4, title: META_STAGE_TITLES["4"] };
  }
  if (status === "persisting" || (status === "processing" && (stage === "persistência" || stage === "STAGE_PERSISTENCE"))) {
    return { stepIndex: 5, title: META_STAGE_TITLES["5"] };
  }
  return { stepIndex: 1, title: META_STAGE_TITLES["1"] };
}

/**
 * Retorna a linha dinâmica: dados complementares quando o backend enviar,
 * senão fallback por etapa para que a linha nunca sumir (evita flick vertical).
 */
export function getMetaDynamicLine(status: string, stage: string, details?: any): string {
  // Paginação: "Página X (Y registros)"
  if (stage === "paginação" || stage === "STAGE_PAGINATION") {
    const pageCount = details?.page_count;
    const totalCollected = details?.total_collected;
    if (pageCount > 0 && totalCollected != null) {
      return translate("utils.toast.pageWithTotal", { page: pageCount, total: totalCollected });
    }
    if (pageCount > 0) return translate("utils.toast.page", { page: pageCount });
    return translate("utils.toast.working");
  }

  // Enriquecimento: "X de Y anúncios"
  // Duas subfasas: creative (total = ads_after_dedup) e status (total = ads_before_dedup). Escolhemos o total pelo payload já enviado.
  if (stage === "enriquecimento" || stage === "STAGE_ENRICHMENT") {
    const adsEnriched = details?.ads_enriched;
    const totalAfterDedup = details?.ads_after_dedup ?? 0;
    const totalBeforeDedup = details?.ads_before_dedup ?? 0;
    const total = (adsEnriched ?? 0) > totalAfterDedup ? totalBeforeDedup || totalAfterDedup : totalAfterDedup || details?.enrichment_total;
    if (adsEnriched != null && total != null && total > 0) {
      return translate("utils.toast.adsOf", { done: adsEnriched, total });
    }
    if (details?.enrichment_batches != null && details?.enrichment_total > 0) {
      return translate("utils.toast.block", { done: details.enrichment_batches, total: details.enrichment_total });
    }
    return translate("utils.toast.fetchingDetails");
  }

  // Formatação
  if (stage === "formatação" || stage === "STAGE_FORMATTING") {
    return translate("utils.toast.optimizing");
  }

  // Persistência (message vem de progress.message no backend, passada via details em buildMetaToastContent)
  if (stage === "persistência" || stage === "STAGE_PERSISTENCE") {
    const msg = details?.message || "";
    if (msg) return msg;
    return translate("utils.toast.saving");
  }

  // Retry do GK: o backend escreve "Instabilidade na Meta. Tentativa 2 de 3 em 15 s…"
  // e o toast mostra o texto dele em vez do genérico.
  if (stage === "meta_retry_wait" && details?.message) return details.message;

  // meta_running ou fallback
  if (status === "meta_running") return translate("utils.toast.requestingMeta");
  return translate("utils.toast.wait");
}

// ----- Meta Ads: Progress Calculation & Toast Content -----

const ESTIMATED_PAGES_COLLECTION = 10;

/**
 * Calcula progressPercent (0-100) baseado em etapas e sub-unidades do Meta.
 */
export function calculateMetaProgressPercent(status: string, details: any, apiProgress?: number): number {
  if (status === "completed") return 100;
  if (status === "failed" || status === "cancelled") return 0;

  const stage = details?.stage || "";

  // Etapa 1 (0-20%): meta_running
  if (status === "meta_running" || status === "meta_completed") {
    if (apiProgress != null && apiProgress >= 0 && apiProgress <= 100) {
      return (apiProgress / 100) * 20;
    }
    return 0;
  }

  // Etapa 2 (20-40%): paginação
  if (status === "processing" && (stage === "paginação" || stage === "STAGE_PAGINATION")) {
    const pageCount = details?.page_count ?? 0;
    const pageProgress = Math.min(pageCount / ESTIMATED_PAGES_COLLECTION, 1);
    return 20 + pageProgress * 20;
  }

  // Etapa 3 (40-60%): enriquecimento
  if (status === "processing" && (stage === "enriquecimento" || stage === "STAGE_ENRICHMENT")) {
    const batchNum = details?.enrichment_batches ?? 0;
    const totalBatches = details?.enrichment_total || 1;
    const enrichProgress = totalBatches > 0 ? Math.min(batchNum / totalBatches, 1) : 0;
    return 40 + enrichProgress * 20;
  }

  // Etapa 4 (60-80%): formatação
  if (status === "processing" && (stage === "formatação" || stage === "STAGE_FORMATTING")) {
    return 60;
  }

  // Etapa 5 (80-100%): persistência
  if (status === "persisting" || (stage === "persistência" || stage === "STAGE_PERSISTENCE")) {
    const msg = details?.message || "";
    if (msg.includes("Salvando anúncios")) return 82;
    if (msg.includes("Salvando métricas")) return 86;
    if (msg.includes("Calculando")) return 90;
    if (msg.includes("Otimizando")) return 94;
    if (msg.includes("Finalizando")) return 98;
    return 80;
  }

  // processing sem stage reconhecido: assumir etapa 2 (início)
  if (status === "processing") return 20;
  return 0;
}

/** Constrói conteúdo das 3 linhas do toast Meta a partir de status e details */
export function buildMetaToastContent(status: string, details: any, topLevelMessage?: string): ProgressToastContent {
  const { stepIndex, title } = getMetaStageInfo(status, details);
  const stage = details?.stage || "";
  const detailsWithMessage = topLevelMessage
    ? { ...details, message: topLevelMessage }
    : details;
  const dynamicLine = getMetaDynamicLine(status, stage, detailsWithMessage);
  return {
    stageLabel: translate("utils.toast.step", { step: stepIndex, total: 5 }),
    stageTitle: title,
    dynamicLine,
    stageContext: "Meta",
  };
}

/**
 * Traduz stages técnicos do backend para mensagens amigáveis (legado)
 */
export function getStageMessage(stage: string, details?: any): string {
  if (stage === "paginação" || stage === "STAGE_PAGINATION") return translate("utils.toast.metaStage2");
  if (stage === "enriquecimento" || stage === "STAGE_ENRICHMENT") return translate("utils.toast.metaStage3");
  if (stage === "formatação" || stage === "STAGE_FORMATTING") return translate("utils.toast.metaStage4");
  if (stage === "persistência" || stage === "STAGE_PERSISTENCE") {
    const msg = details?.message || "";
    if (msg.includes("Salvando anúncios")) return translate("utils.toast.stageSavingAds");
    if (msg.includes("Salvando métricas")) return translate("utils.toast.stageSavingMetrics");
    if (msg.includes("Calculando")) return translate("utils.toast.stageCalculating");
    if (msg.includes("Otimizando")) return translate("utils.toast.stageFinishing");
    if (msg.includes("Finalizando")) return translate("utils.toast.stageConcluding");
    return translate("utils.toast.stageSaving");
  }
  if (stage === "lendo_planilha") return translate("utils.toast.readingSheet");
  if (stage === "processando_dados") return translate("utils.toast.processingData");
  if (stage.includes("persistindo")) return translate("utils.toast.savingData");
  return details?.message || translate("utils.toast.processing");
}

/**
 * Traduz status do job para mensagem de progresso (legado)
 */
export function getStatusMessage(status: string, stage?: string, details?: any): string {
  if (status === "meta_running") return translate("utils.toast.preparing");
  if (status === "processing") return stage ? getStageMessage(stage, details) : translate("utils.toast.processing");
  if (status === "persisting") return getStageMessage("persistência", details);
  if (status === "completed") return translate("utils.toast.done");
  if (status === "failed") return translate("utils.toast.failedUpdate");
  if (status === "cancelled") return translate("utils.toast.cancelledShort");
  return translate("utils.toast.processing");
}

/** Conteúdo do toast de progresso em etapas (Meta, Sheets, Transcrição). */
export interface ProgressToastContent {
  stageLabel: string;
  stageTitle: string;
  dynamicLine: string;
  /** Contexto da etapa (ex.: "Meta", "Transcrevendo") para exibição no toast. */
  stageContext?: string;
  /** Linha auxiliar mono-space exibida apenas no estado de erro (ex.: trace_id, account_id). */
  diagnosticLine?: string;
}

/** @deprecated Use ProgressToastContent */
export type MetaProgressToastContent = ProgressToastContent;

// ----- Google Sheets Sync -----
const SHEETS_TOTAL_STAGES = 3;
const SHEETS_STAGE_TITLES: Record<string, string> = {
  get "1"() { return translate("utils.toast.readingSheet"); },
  get "2"() { return translate("utils.toast.processingData"); },
  get "3"() { return translate("utils.toast.savingData"); },
};

export function getSheetsStageInfo(status: string, details?: any): { stepIndex: number; title: string } {
  const stage = details?.stage || "";
  if (status === "completed" || status === "cancelled" || status === "failed") {
    return { stepIndex: SHEETS_TOTAL_STAGES, title: SHEETS_STAGE_TITLES["3"] };
  }
  if (status === "persisting") return { stepIndex: 3, title: SHEETS_STAGE_TITLES["3"] };
  if (status === "processing") {
    if (stage === "lendo_planilha") return { stepIndex: 1, title: SHEETS_STAGE_TITLES["1"] };
    if (stage === "processando_dados") return { stepIndex: 2, title: SHEETS_STAGE_TITLES["2"] };
    if (stage === "persistindo") return { stepIndex: 3, title: SHEETS_STAGE_TITLES["3"] };
    return { stepIndex: 1, title: SHEETS_STAGE_TITLES["1"] };
  }
  return { stepIndex: 1, title: SHEETS_STAGE_TITLES["1"] };
}

export function getSheetsDynamicLine(status: string, stage: string, details?: any): string {
  if (status === "completed") {
    const rows = details?.rows_updated ?? details?.updated_rows;
    if (rows != null && rows > 0) return translate("utils.toast.rowsUpdated", { count: rows });
    return translate("utils.toast.importDone");
  }
  if (stage === "lendo_planilha") {
    const rows = details?.rows_read;
    if (rows != null && rows > 0) return translate("utils.toast.rowsRead", { count: rows });
    return translate("utils.toast.connectingSheet");
  }
  if (stage === "processando_dados") {
    const rows = details?.rows_processed;
    if (rows != null && rows > 0) return translate("utils.toast.rowsProcessed", { count: rows });
    return translate("utils.toast.validating");
  }
  if (stage === "persistindo" || status === "persisting") {
    return translate("utils.toast.applyingLeadscore");
  }
  return translate("utils.toast.preparingImport");
}

/**
 * Conteúdo para toast de progresso do Google Sheets (layout 3 linhas).
 * overrideDynamicLine opcional para mensagem custom (ex.: erro de rede).
 */
export function buildSheetsToastContent(status: string, details?: any, overrideDynamicLine?: string): ProgressToastContent {
  const { stepIndex, title } = getSheetsStageInfo(status, details);
  const stage = details?.stage ?? "";
  const dynamicLine = overrideDynamicLine ?? getSheetsDynamicLine(status, stage, details);
  return {
    stageLabel: translate("utils.toast.step", { step: stepIndex, total: SHEETS_TOTAL_STAGES }),
    stageTitle: title,
    dynamicLine,
    stageContext: "Leadscore",
  };
}

/** Percentual 0–100 para barra do Sheets (3 etapas). */
export function calculateSheetsProgressPercent(status: string, details?: any): number {
  if (status === "completed") return 100;
  if (status === "cancelled" || status === "failed") return 0;
  const { stepIndex } = getSheetsStageInfo(status, details);
  // Última etapa (persistência) segura em 95% até o job concluir — evita barra cheia com spinner girando.
  // Só chega a 100% no status "completed" (tratado acima). Espelha o comportamento do Meta.
  if (stepIndex >= SHEETS_TOTAL_STAGES) return 95;
  const pctPerStep = 100 / SHEETS_TOTAL_STAGES;
  return Math.min(100, Math.round(stepIndex * pctPerStep));
}

/** Número de etapas do toast de progresso do Google Sheets (para showProgressToast/updateProgressToast). */
export const SHEETS_TOAST_TOTAL_STEPS = SHEETS_TOTAL_STAGES;

/** Label padronizado para toasts de progresso do Sheets: "Planilha: {title}". */
export function getSheetsProgressPackLabel(title: string): string {
  return translate("utils.toast.sheetLabel", { title: title || translate("utils.toast.importFallback") });
}

// ----- Transcrição -----
const TRANSCRIPTION_TOTAL_STAGES = 2;
const TRANSCRIPTION_STAGE_TITLES: Record<string, string> = {
  get "1"() { return translate("utils.toast.transcriptionStage1"); },
  get "2"() { return translate("utils.toast.transcriptionStage2"); },
};

export function getTranscriptionStageInfo(status: string, details?: any): { stepIndex: number; title: string } {
  const total = Math.max(0, Number(details?.total ?? 0));
  const done = Math.max(0, Number(details?.done ?? 0));
  if (status === "completed" || status === "cancelled" || status === "failed") {
    return { stepIndex: TRANSCRIPTION_TOTAL_STAGES, title: translate("utils.toast.done") };
  }
  if (status === "processing") {
    if (total > 0 || done > 0) return { stepIndex: 2, title: TRANSCRIPTION_STAGE_TITLES["2"] };
    return { stepIndex: 1, title: TRANSCRIPTION_STAGE_TITLES["1"] };
  }
  return { stepIndex: 1, title: TRANSCRIPTION_STAGE_TITLES["1"] };
}

function formatTranscriptionCount(count: number): string {
  return translate("utils.toast.transcribedCount", { count });
}

export function getTranscriptionDynamicLine(status: string, details?: any): string {
  const total = Math.max(0, Number(details?.total ?? 0));
  const done = Math.max(0, Number(details?.done ?? 0));
  if (status === "completed") {
    const success = Number(details?.success_count ?? done);
    return formatTranscriptionCount(success);
  }
  if (status === "processing" && total > 0) {
    const current = Math.min(done, total);
    return translate("utils.toast.adsProgress", { done: current, total });
  }
  return translate("utils.toast.preparingAds");
}

/**
 * Conteúdo para toast de progresso da transcrição (layout 3 linhas).
 * overrideDynamicLine opcional para mensagem custom (ex.: erro de rede).
 */
export function buildTranscriptionToastContent(status: string, details?: any, overrideDynamicLine?: string): ProgressToastContent {
  const { stepIndex, title } = getTranscriptionStageInfo(status, details);
  const dynamicLine = overrideDynamicLine ?? getTranscriptionDynamicLine(status, details);
  return {
    stageLabel: translate("utils.toast.step", { step: stepIndex, total: TRANSCRIPTION_TOTAL_STAGES }),
    stageTitle: title,
    dynamicLine,
    stageContext: translate("utils.toast.transcribing"),
  };
}

/**
 * Percentual 0–100 para a barra da transcrição.
 * Etapa 1 (Preparando): 0%.
 * Etapa 2 (Transcrevendo anúncios): barra sobe aos poucos conforme (anúncios já transcritos / total de anúncios) * 100.
 * Concluído: 100%.
 */
export function calculateTranscriptionProgressPercent(status: string, details?: any): number {
  if (status === "completed") return 100;
  if (status === "cancelled" || status === "failed") return 0;
  const { stepIndex } = getTranscriptionStageInfo(status, details);
  const total = Math.max(0, Number(details?.total ?? 0));
  const done = Math.max(0, Number(details?.done ?? 0));
  if (stepIndex === 1) return 0;
  // Etapa 2: percentual de anúncios já transcritos em relação ao total
  if (total > 0) return Math.min(100, Math.round((done / total) * 100));
  return 0;
}

function renderProgressToastContent(
  packName: string,
  progress: number,
  stagedContent: ProgressToastContent | undefined,
  message: string | undefined,
  onCancel: (() => void) | undefined,
  icon: ReactNode | undefined,
  currentStep: number,
  totalSteps: number,
  inlineError?: boolean,
) {
  return (
    <ProgressToastCard
      packName={packName}
      progress={progress}
      stagedContent={stagedContent}
      message={message}
      onCancel={onCancel}
      icon={icon}
      currentStep={currentStep}
      totalSteps={totalSteps}
      inlineError={inlineError}
      animated
    />
  );
}

/**
 * Calcula valor da barra: se progressPercent for fornecido, usa direto;
 * senão usa (currentStep/totalSteps)*100 como fallback.
 */
function resolveProgressValue(progressPercent: number | undefined, currentStep: number, totalSteps: number): number {
  if (progressPercent !== undefined && typeof progressPercent === "number") {
    return Math.min(100, Math.max(0, progressPercent));
  }
  return totalSteps > 0 ? Math.min(100, Math.max(0, (currentStep / totalSteps) * 100)) : 0;
}

function getToastCardOptions(toastId: string, duration: number = Infinity, dismissible?: boolean) {
  return {
    id: toastId,
    duration,
    dismissible,
    unstyled: true as const,
    className: "toast-card-shell",
  };
}

/**
 * Id do toast de erro derivado do toast de progresso.
 *
 * O erro NÃO reusa o id do progresso: com a pilha fechada (expand={false}), o card terminal
 * herdaria a posição do progresso e ficaria soterrado atrás dos toasts mais novos — persistente,
 * exigindo ação e invisível. Por isso ele sai do sonner e vira card em região própria
 * (ErrorCardStack), no mesmo canto e logo abaixo da pilha. Este id é a chave lá.
 */
export function errorToastIdFor(toastId: string): string {
  return `${toastId}--error`;
}

/** Fecha o card de erro derivado deste toast de progresso, se existir. */
export function dismissErrorCard(toastId: string) {
  useErrorCardsStore.getState().dismiss(errorToastIdFor(toastId));
}

/**
 * Mostra toast de progresso para atualização de pack.
 * stagedContent: layout em 3 linhas (Etapa X de Y; título; linha dinâmica). Sem ele, usa fallback "etapa X/Y".
 * progressPercent: 0–100 para a barra; se omitido, usa currentStep/totalSteps.
 */
export function showProgressToast(
  toastId: string,
  packName: string,
  currentStep: number,
  totalSteps: number,
  message?: string,
  onCancel?: () => void,
  icon?: ReactNode,
  stagedContent?: ProgressToastContent,
  progressPercent?: number,
  inlineError?: boolean,
) {
  const progress = resolveProgressValue(progressPercent, currentStep, totalSteps);
  toast.loading(
    renderProgressToastContent(packName, progress, stagedContent, message, onCancel, icon, currentStep, totalSteps, inlineError),
    getToastCardOptions(toastId),
  );
}

/**
 * Atualiza toast de progresso existente.
 * Alias de showProgressToast — sonner deduplica pelo toastId, mas mantemos o nome semântico nos callsites.
 */
export const updateProgressToast = showProgressToast;

/**
 * Mostra toast de "Cancelando..." - usado quando usuário clica no botão cancelar
 * Não tem botão de cancelar (evita cliques múltiplos)
 */
export function showCancellingToast(toastId: string, packName: string, icon?: ReactNode) {
  toast.loading(
    <ProgressToastCard packName={packName} progress={0} currentStep={1} totalSteps={1} icon={icon} cancelling animated />,
    getToastCardOptions(toastId),
  );
}

// Ícones reutilizados nos toasts terminais (criados uma vez por módulo).
const META_TOAST_ICON = <MetaIcon className="h-5 w-5 flex-shrink-0" />;
const SHEETS_TOAST_ICON = <GoogleSheetsIcon className="h-5 w-5 flex-shrink-0" />;
const TRANSCRIPTION_TOAST_ICON = <IconMicrophone className="h-5 w-5 flex-shrink-0 text-primary-foreground" />;

export function getTerminalContextMeta(context?: "meta" | "sheets" | "transcription"): { stageContext?: string; icon?: ReactNode } {
  if (context === "meta") return { stageContext: "Meta", icon: META_TOAST_ICON };
  if (context === "sheets") return { stageContext: "Leadscore", icon: SHEETS_TOAST_ICON };
  if (context === "transcription") return { stageContext: translate("utils.toast.transcription"), icon: TRANSCRIPTION_TOAST_ICON };
  return {};
}

/**
 * Finaliza toast de progresso com sucesso ou erro reutilizando o ProgressToastCard.
 * - Sucesso: progress=100 → variant "success" (gradiente verde + barra cheia). Auto-dismiss em durationSeconds (padrão 5s).
 *   O Toaster usa pauseWhenPageIsHidden, então a contagem só corre com a aba visível.
 * - Erro: inlineError + terminal → variant "error" (gradiente vermelho) + botão X "Fechar". Persistente até o usuário fechar.
 */
export function finishProgressToast(
  toastId: string,
  success: boolean,
  message: string,
  options?: { durationSeconds?: number; context?: "meta" | "sheets" | "transcription"; packName?: string; diagnosticLine?: string },
) {
  const { stageContext, icon } = getTerminalContextMeta(options?.context);
  const packName = options?.packName ?? "";

  if (!success) {
    // Erro sai da pilha e vai para a região própria, logo abaixo dela: dentro do baralho
    // fechado ele seria soterrado pelas atualizações seguintes do lote — persistente,
    // exigindo ação e invisível. Ver lib/store/errorCards.
    toast.dismiss(toastId);
    useErrorCardsStore.getState().push({
      id: errorToastIdFor(toastId),
      packName,
      message,
      context: options?.context,
      diagnosticLine: options?.diagnosticLine,
    });
    return;
  }

  const stagedContent: ProgressToastContent = {
    stageLabel: translate("utils.toast.done"),
    stageTitle: translate("utils.toast.done"),
    dynamicLine: message,
    stageContext,
  };

  const seconds = options?.durationSeconds;
  const successDuration = seconds != null && seconds > 0 ? seconds * 1000 : 5000;

  const card = (
    // packName vazio é tratado pelo card (cabeçalho sem o nome). Nunca cair para
    // `message` aqui: a mensagem já é a linha principal e apareceria duplicada
    // no cabeçalho ("Atualizando <mensagem inteira> — Concluído").
    <ProgressToastCard
      packName={packName}
      progress={100}
      currentStep={1}
      totalSteps={1}
      stagedContent={stagedContent}
      icon={icon}
      terminal
      animated={false}
      countdownMs={successDuration}
    />
  );

  // Sucesso fica no lugar do progresso: o toast do próximo pack nasce depois e o sonner
  // põe o mais novo na frente, então o verde encolhe para trás e some sozinho.
  toast.success(card, getToastCardOptions(toastId, successDuration));
}

/**
 * Mostra toast de job pausado aguardando reconexão do Google
 * Não pode ser fechado - usuário deve usar os botões
 */
export function showPausedJobToast(toastId: string, packName: string, onReconnect: () => void, onCancel: () => void, canReconnect: boolean = true, ownerName?: string | null) {
  toast.warning(
    <PausedToastCard packName={packName} onReconnect={onReconnect} onCancel={onCancel} canReconnect={canReconnect} ownerName={ownerName} animated />,
    getToastCardOptions(toastId, Infinity, false),
  );
}

/**
 * Fecha um toast específico pelo ID
 */
export function dismissToast(toastId: string) {
  toast.dismiss(toastId);
}
