"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { IconLoader2, IconInfoCircle, IconAlertTriangle, IconCalculator, IconTrash, IconChevronDown, IconDeviceFloppy, IconPencil, IconLinkOff } from "@tabler/icons-react";

import { AppDialog } from "@/components/common/AppDialog";
import { BulkApplyReviewDialog } from "@/components/common/BulkApplyReviewDialog";
import { ConfirmDialog } from "@/components/common/ConfirmDialog";
import { ScrollRegion } from "@/components/common/ScrollRegion";
import { StatePanel } from "@/components/common/States";
import { LeadEconomicsEditor } from "@/components/packs/LeadEconomicsEditor";
import { TargetCprRowsEditor } from "@/components/packs/TargetCprRowsEditor";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api/endpoints";
import { useClientPacks } from "@/lib/hooks/useClientSession";
import { useSettingsStore } from "@/lib/store/settings";
import { normalizeLeadEconomics, type LeadEconomics } from "@/lib/utils/leadEconomics";
import {
  decideLeadEconomicsPayload,
  editLeadEconomicsDraft,
  isLeadEconomicsEditDirty,
  leadEconomicsEditPanel,
  openLeadEconomicsEdit,
  removeLeadEconomicsEdit,
  startLeadEconomicsEdit,
  undoRemoveLeadEconomicsEdit,
  type LeadEconomicsDraft,
  type LeadEconomicsEditPanel,
  type LeadEconomicsEditState,
} from "@/lib/utils/leadEconomicsDraft";
import {
  buildPackJudgmentPayload,
  formatActionTypeLabel,
  isPackJudgmentFormDirty,
  packJudgmentFormValues,
  parseJudgmentNumber,
  resolvePackCurrency,
  type PackJudgmentFormValues,
} from "@/lib/utils/packJudgmentForm";
import {
  buildBulkPackJudgmentPayload,
  bulkFieldEffect,
  changedBulkTargets,
  bulkJudgmentStorePatch,
  describeMqlValues,
  resolveBulkPackCurrency,
  seedBulkJudgment,
  summarizeBulkJudgment,
  type BulkJudgmentSeed,
  type BulkPackJudgmentPayload,
  type BulkPackJudgmentResponse,
} from "@/lib/utils/packJudgmentBulk";
import { reviewBulkJudgment, type BulkReview } from "@/lib/utils/bulkApplyReview";
import { logger } from "@/lib/utils/logger";
import type { JudgmentGovernor, JudgmentPreset } from "@/lib/utils/folderJudgment";
import { presetBodyFromForm, presetGovernor, presetToForm } from "@/lib/utils/judgmentPresets";
import { cn } from "@/lib/utils/cn";
import { rowsFromTargets, targetsFromRows, type TargetCprRow } from "@/lib/utils/targetCprRows";
import { listNames } from "@/lib/utils/bulkSheetSync";
import { showError, showInfo, showSuccess, showWarning } from "@/lib/utils/toast";
import type { AdsPack } from "@/lib/types";

interface PackJudgmentDialogProps {
  pack: AdsPack | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /**
   * Moeda da CONTA de anúncios do pack (`findAdAccountCurrency`), resolvida por quem
   * abre o diálogo com a lista de contas que já carrega. O ticket da economia do
   * lead é comparado com o gasto da Meta, que vem nessa moeda. Ausente (pack
   * compartilhado de conta alheia, conta ainda sem moeda) → moeda das preferências.
   */
  accountCurrency?: string | null;
  /**
   * Configuração em MASSA: os mesmos critérios para todos estes packs (dono ou
   * editor em cada um — quem abre já filtrou os de leitura). Campo não mexido fica
   * como está em cada pack; mexido vale para todos. Ignora `pack`.
   */
  bulkPacks?: AdsPack[] | null;
  /** Ação vinda do menu de uma pasta: ela também guarda o critério para os packs que entrarem depois. */
  folderId?: string | null;
  /** Depois de guardar o critério na pasta (a página relê as pastas: quem manda mudou). */
  onFolderSaved?: () => void;
  /** Em massa: a moeda da conta de CADA pack, na ordem de `bulkPacks`. */
  accountCurrencies?: Array<string | null>;
}

const EMPTY_FORM: PackJudgmentFormValues = { mql: "", targets: {} };

/**
 * As três seções em abas: a economia do lead sozinha é mais alta que a tela, e as
 * outras duas sumiam embaixo dela. Erro de validação no save leva para a aba dele.
 */
type JudgmentTab = "mql" | "cpr" | "economics";
const TAB_OF_FIELD: Record<"mql" | "target" | "economics", JudgmentTab> = { mql: "mql", target: "cpr", economics: "economics" };

/**
 * Configuração de julgamento do pack.
 *
 * Não há mais herança da conta (migration 110): estes valores existem só aqui.
 * Campo vazio significa NÃO DEFINIDO — e não zero. Sem corte de leadscore, MQL e
 * CPMQL ficam indisponíveis nas telas, o que é o comportamento correto: zero
 * contaria todo lead como qualificado e produziria um CPMQL excelente e falso.
 *
 * Em MASSA (`bulkPacks`), a mesma tela vale para N packs: abre pré-preenchida só
 * onde todos concordam, e o save manda apenas o que foi mexido (ver
 * `packJudgmentBulk.ts` — mexido e vazio limpa em todos).
 */
export function PackJudgmentDialog({ pack, open, onOpenChange, accountCurrency, bulkPacks, folderId, onFolderSaved, accountCurrencies }: PackJudgmentDialogProps) {
  const t = useTranslations("packs.judgment");
  const tc = useTranslations("packs.common");
  const { updatePack } = useClientPacks();
  // Pasta vazia (folderId, sem packs) também é uma ação em massa: o critério fica guardado nela.
  const isBulk = !!bulkPacks && (bulkPacks.length > 0 || !!folderId);
  // Preferência só como reserva: ela acompanha a conta apenas quando todas as contas
  // do usuário têm a mesma moeda, e em pack compartilhado é a moeda de quem vê — por
  // isso o editor avisa quando é ela que está valendo.
  const settingsCurrency = useSettingsStore((state) => state.settings.currency);
  const bulkCurrency = useMemo(
    () => (isBulk ? resolveBulkPackCurrency(accountCurrencies ?? [], settingsCurrency) : null),
    [isBulk, accountCurrencies, settingsCurrency]
  );
  const { code: currency, fromAccount: currencyFromAccount } = bulkCurrency ?? resolvePackCurrency(accountCurrency, settingsCurrency);

  const [isSaving, setIsSaving] = useState(false);
  // Como os campos abriram: é a referência de "há alteração a perder".
  const [initialForm, setInitialForm] = useState<PackJudgmentFormValues>(EMPTY_FORM);
  const [mqlValue, setMqlValue] = useState("");
  // CPR alvo em LINHAS (só eventos com meta); o mapa com todos os eventos, que o resto
  // do diálogo usa, é derivado delas logo abaixo (`targetsFromRows`).
  const [targetRows, setTargetRows] = useState<TargetCprRow[]>([]);
  const [tab, setTab] = useState<JudgmentTab>("mql");
  // Semente da abertura em massa: valores acordados, divergências, união dos eventos.
  const [bulkSeed, setBulkSeed] = useState<BulkJudgmentSeed | null>(null);

  // Economia do lead. `economicsSaved` é o gravado já normalizado (null também
  // quando é inválido); `economicsRawExists` diz se a coluna tem QUALQUER coisa — é
  // o que deixa apagar um cadastro inválido, que o editor não consegue mostrar.
  const [economicsSaved, setEconomicsSaved] = useState<LeadEconomics | null>(null);
  const [economicsRawExists, setEconomicsRawExists] = useState(false);
  const [economics, setEconomics] = useState<LeadEconomicsEditState>(() => openLeadEconomicsEdit(null));
  const [showEconomicsErrors, setShowEconomicsErrors] = useState(false);
  // "Descartar alterações?" aberto por cima (X ou Cancelar com algo a perder).
  const [confirmingDiscard, setConfirmingDiscard] = useState(false);
  // Em massa, quando o save sobrescreve algo: o resumo aberto por cima, com o payload
  // já validado esperando o "Aplicar".
  const [pendingBulk, setPendingBulk] = useState<{ payload: BulkPackJudgmentPayload; review: BulkReview } | null>(null);

  // Dono único (186/187): o que uma pasta define não muda pelo pack. Um pack: os campos
  // travados aparecem com o valor da pasta e desabilitados. Em massa por seleção: aviso
  // (o servidor grava nos packs governados só o que a pasta não define).
  const [governor, setGovernor] = useState<JudgmentGovernor | null>(null);
  const [bulkGovernedCount, setBulkGovernedCount] = useState(0);
  const [governorReady, setGovernorReady] = useState(true);
  // Preset escolhido no menu e ainda não salvo: o formulário já mostra o critério dele, travado.
  const [pendingPreset, setPendingPreset] = useState<JudgmentPreset | null>(null);
  // "Editar preset": o formulário passa a ser SÓ o preset, e o Salvar grava nele (e em quem o usa).
  const [editingPreset, setEditingPreset] = useState(false);

  // Eventos do pack/pasta mais os que quem trava define fora deles: senão a meta travada
  // nem apareceria (e sumiria do mapa que o Salvar manda).
  const lockedTargetCpr = (pendingPreset?.judgment ?? governor?.judgment)?.target_cpr;
  const conversionTypes = useMemo(() => {
    const base = isBulk ? (bulkSeed?.conversionTypes ?? []) : Array.isArray(pack?.conversion_types) ? pack!.conversion_types : [];
    const extra = Object.keys(lockedTargetCpr ?? {}).filter((event) => !base.includes(event));
    return extra.length > 0 ? [...base, ...extra] : base;
  }, [isBulk, bulkSeed, pack, lockedTargetCpr]);

  const targets = useMemo(() => targetsFromRows(targetRows, conversionTypes), [targetRows, conversionTypes]);

  const packCount = isBulk ? bulkPacks!.length : 1;
  // Direto dos packs (não da semente, que só existe depois do primeiro efeito): senão a
  // abertura em massa piscaria "nenhum pack tem planilha" por um quadro.
  const packsWithSheet = isBulk ? bulkPacks!.filter((p) => !!p.sheet_integration).length : pack?.sheet_integration ? 1 : 0;
  // Em massa basta UM pack com planilha para os campos de leadscore fazerem sentido;
  // os sem planilha recebem o critério e ele passa a valer quando a conectarem.
  // Na pasta, o critério vale para os packs que entrarem depois: dá para definir mesmo
  // sem nenhum pack com planilha hoje.
  const hasSheetIntegration = packsWithSheet > 0 || !!folderId;
  const economicsDivergent = isBulk && !!bulkSeed?.divergent.economics;

  // Foco depois de trocar o conteúdo da seção: o botão clicado some junto com o
  // estado que o mostrava, e sem isto o foco cairia no topo do diálogo (teclado e
  // leitor de tela voltariam a atravessar corte de MQL e CPR alvo). O pedido é o
  // PAINEL que o próximo estado mostra (`leadEconomicsEditPanel`) e cada painel tem
  // um controle com ref de callback que o atende — pedido e painel saem da mesma
  // função, então nunca fica pedido sem quem atenda. Só foca com troca pendente:
  // abrir o diálogo não rouba o foco de ninguém.
  const focusPendingRef = useRef<LeadEconomicsEditPanel | null>(null);
  const focusRefs = useMemo(() => {
    const focusIfPending = (panel: LeadEconomicsEditPanel) => (element: HTMLElement | null) => {
      if (element && focusPendingRef.current === panel) {
        focusPendingRef.current = null;
        element.focus();
      }
    };
    return {
      editor: focusIfPending("editor"),
      removed: focusIfPending("removed"),
      invalid: focusIfPending("invalid"),
      empty: focusIfPending("empty"),
    };
  }, []);

  function applyBulkSeed(seed: BulkJudgmentSeed) {
    setBulkSeed(seed);
    setInitialForm(seed.form);
    setMqlValue(seed.form.mql);
    setTargetRows(rowsFromTargets(seed.form.targets, seed.conversionTypes));
    setTab(seed.packsWithSheet > 0 || folderId ? "mql" : "cpr");
    setEconomicsSaved(seed.economicsSaved);
    setEconomicsRawExists(seed.economicsRawExists);
    setEconomics(openLeadEconomicsEdit(seed.economicsSaved));
    setShowEconomicsErrors(false);
  }

  // Reidrata o formulário toda vez que abre — sem isto, reabrir para outro pack
  // mostraria o estado do pack anterior.
  useEffect(() => {
    // O componente fica montado entre aberturas (a página só troca o `pack`): pedido
    // de foco que sobrou da abertura anterior não pode roubar o foco desta. Zera
    // também ao FECHAR: na reabertura, as refs do primeiro render (ainda com o estado
    // da abertura anterior) se ligam antes deste efeito rodar.
    focusPendingRef.current = null;
    setConfirmingDiscard(false);
    setPendingBulk(null);
    if (!open) return;

    if (bulkPacks && (bulkPacks.length > 0 || folderId)) {
      applyBulkSeed(seedBulkJudgment(bulkPacks));
      return;
    }
    setBulkSeed(null);
    if (!pack) return;

    const types = Array.isArray(pack.conversion_types) ? pack.conversion_types : [];
    const initial = packJudgmentFormValues(pack, types);
    setInitialForm(initial);
    setMqlValue(initial.mql);
    setTargetRows(rowsFromTargets(initial.targets, types));
    // Sem planilha, corte e economia só têm o aviso: abre onde há o que editar.
    setTab(pack.sheet_integration ? "mql" : "cpr");

    // Cadastro inválido conta como não configurado (mesma regra das telas que o leem).
    const savedEconomics = normalizeLeadEconomics(pack.lead_economics);
    setEconomicsSaved(savedEconomics);
    setEconomicsRawExists(pack.lead_economics !== null && pack.lead_economics !== undefined);
    setEconomics(openLeadEconomicsEdit(savedEconomics));
    setShowEconomicsErrors(false);
  }, [open, pack, bulkPacks]);

  // Pasta vazia: não há pack de onde semear; o que vale é o que a pasta já guardou.
  // Vira um "pack" de mentira para a mesma semente (eventos = os que a pasta tem meta).
  useEffect(() => {
    if (!open || !folderId || !bulkPacks || bulkPacks.length > 0) return;
    let cancelled = false;
    api.folders
      .getJudgment(folderId)
      .then((res) => {
        const doc = res.judgment;
        if (cancelled || !doc) return;
        const asPack = {
          id: folderId,
          mql_leadscore_min: doc.mql_leadscore_min ?? null,
          target_cpr: doc.target_cpr ?? null,
          lead_economics: doc.lead_economics ?? null,
          conversion_types: Object.keys(doc.target_cpr ?? {}),
        } as unknown as AdsPack;
        applyBulkSeed(seedBulkJudgment([asPack]));
      })
      .catch((e) => logger.warn("Não deu para ler o critério guardado na pasta:", e));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- semear só na abertura
  }, [open, folderId, bulkPacks]);

  useEffect(() => {
    setGovernor(null);
    setBulkGovernedCount(0);
    const ids = !open || folderId ? [] : isBulk ? bulkPacks!.map((p) => p.id) : pack ? [pack.id] : [];
    setGovernorReady(ids.length === 0 && !(open && folderId));
    if (open && folderId) {
      // Pasta vinculada a um preset (217): os campos DELE (não os da pasta) travam no diálogo.
      let cancelledFolder = false;
      api.folders
        .getJudgment(folderId)
        .then((res) => {
          if (cancelledFolder || !res.preset) return;
          setGovernor(presetGovernor({ id: res.preset.id, name: res.preset.name ?? "", judgment: res.preset.judgment ?? {} }, res.preset.owned));
        })
        .catch((e) => logger.warn("Não deu para saber se a pasta usa um preset:", e))
        .finally(() => {
          if (!cancelledFolder) setGovernorReady(true);
        });
      return () => {
        cancelledFolder = true;
      };
    }
    if (ids.length === 0) return;
    let cancelled = false;
    api.analytics
      .getJudgmentGovernors(ids)
      .then((res) => {
        if (cancelled) return;
        const found = res.governors ?? {};
        if (isBulk) {
          setBulkGovernedCount(Object.keys(found).length);
          return;
        }
        const g = found[ids[0]] ?? null;
        setGovernor(g);
        if (g && pack) {
          // Campos travados mostram o valor DA PASTA (é o que vale e o que o servidor aceita),
          // inclusive se o pack tiver ficado com outro valor gravado.
          const own = Array.isArray(pack.conversion_types) ? pack.conversion_types : [];
          const types = [...own, ...Object.keys(g.judgment.target_cpr ?? {}).filter((event) => !own.includes(event))];
          const base = packJudgmentFormValues(pack, types);
          const next = { ...base, targets: { ...base.targets } };
          if (typeof g.judgment.mql_leadscore_min === "number") next.mql = String(g.judgment.mql_leadscore_min);
          for (const [event, value] of Object.entries(g.judgment.target_cpr ?? {})) next.targets[event] = String(value);
          setInitialForm(next);
          setMqlValue(next.mql);
          setTargetRows(rowsFromTargets(next.targets, types));
        }
      })
      .catch((e) => logger.warn("Não deu para saber se uma pasta define o critério:", e))
      .finally(() => {
        if (!cancelled) setGovernorReady(true);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- pack?.id: um refresh do pack não pode refazer a leitura e descartar o que está sendo digitado
  }, [open, folderId, isBulk, bulkPacks, pack?.id]);
  // ── Presets (217) ──
  // Só num pack (que não siga pasta) ou numa pasta; na seleção em massa, não.
  const [presets, setPresets] = useState<JudgmentPreset[]>([]);
  // O formulário antes de escolher/editar um preset: "Sem preset" e "Cancelar edição" o devolvem.
  const formSnapshot = useRef<{ mql: string; rows: TargetCprRow[]; economics: LeadEconomicsEditState; saved: LeadEconomics | null } | null>(null);
  const [presetName, setPresetName] = useState("");
  const [namingPreset, setNamingPreset] = useState(false);
  const [confirmingPresetDelete, setConfirmingPresetDelete] = useState(false);
  const followsFolder = !!governor && !governor.preset_id;
  const presetsAvailable = (!isBulk && !!pack && !followsFolder) || !!folderId;

  useEffect(() => {
    setPendingPreset(null);
    setEditingPreset(false);
    setNamingPreset(false);
    setConfirmingPresetDelete(false);
    if (!open || (isBulk && !folderId)) return;
    let cancelled = false;
    api.judgmentPresets
      .list()
      .then((res) => {
        if (!cancelled) setPresets(res.presets ?? []);
      })
      .catch((e) => logger.warn("Não deu para ler os presets de critério:", e));
    return () => {
      cancelled = true;
    };
  }, [open, isBulk, folderId]);

  const effectiveGovernor = pendingPreset ? presetGovernor(pendingPreset, true) : governor;
  const linkedPreset = !pendingPreset && governor?.preset_id ? governor : null;
  const activePresetName = pendingPreset?.name ?? linkedPreset?.preset_name ?? null;
  const lockGovernor = editingPreset ? null : effectiveGovernor;
  const lockNote = lockGovernor
    ? lockGovernor.preset_id
      ? t("lockedByPreset", { preset: lockGovernor.preset_name ?? "" })
      : lockGovernor.full
        ? t("lockedByFolderPreset", { preset: lockGovernor.folder_preset_name ?? "", folder: lockGovernor.folder_name ?? "" })
        : lockGovernor.folder_name
        ? t("lockedByFolder", { folder: lockGovernor.folder_name })
        : t("lockedByFolderUnknown")
    : null;
  // Preset (direto ou pela pasta): o critério inteiro é dele, inclusive o que está vazio.
  const fullLock = !!lockGovernor?.full;
  const mqlLocked = !!lockGovernor && (fullLock || "mql_leadscore_min" in lockGovernor.judgment);
  const economicsLocked = !!lockGovernor && (fullLock || "lead_economics" in lockGovernor.judgment);
  const lockedEvents = useMemo(() => new Set(Object.keys(lockGovernor?.judgment.target_cpr ?? {})), [lockGovernor]);
  // Até saber quem manda, nada é editável (senão o que se digitasse poderia ser recusado).
  const fieldsBusy = isSaving || !governorReady;
  // Com preset escolhido, o Salvar só vincula: o que se digitasse fora dele se perderia.
  const formFrozen = fieldsBusy || !!pendingPreset || fullLock;

  const parsedMql = parseJudgmentNumber(mqlValue);
  // Em massa com packs que discordam, a seção abre como "não configurada" (com o
  // aviso de divergência), não como "cadastro gravado inválido" — mas o `Remover`
  // continua sabendo que há cadastro a apagar (`economicsRawExists`).
  const savedEconomicsInfo = useMemo(
    () => ({ valid: economicsSaved !== null, rawExists: economicsDivergent ? false : economicsRawExists }),
    [economicsSaved, economicsRawExists, economicsDivergent]
  );
  const economicsPanel = leadEconomicsEditPanel(economics, savedEconomicsInfo);

  const handleMqlChange = useCallback((value: string) => {
    setMqlValue(value);
  }, []);

  const handleEconomicsChange = useCallback((next: LeadEconomicsDraft) => {
    setEconomics(editLeadEconomicsDraft(next));
  }, []);

  /** Troca o estado da seção e pede o foco para o painel que ele vai mostrar. */
  const transitionEconomics = useCallback(
    (next: LeadEconomicsEditState) => {
      focusPendingRef.current = leadEconomicsEditPanel(next, savedEconomicsInfo);
      setEconomics(next);
    },
    [savedEconomicsInfo]
  );

  const startEconomics = useCallback(() => {
    // O corte do campo acima, mesmo antes de salvar: é o que a pessoa está vendo.
    transitionEconomics(startLeadEconomicsEdit(parsedMql));
    setShowEconomicsErrors(false);
  }, [parsedMql, transitionEconomics]);

  // Sem confirmação: nada é apagado aqui, e o "Desfazer" devolve o que havia na
  // tela (inclusive o que foi digitado e não salvo). Formulário que ninguém tocou,
  // sem nada gravado, volta direto a "não configurada".
  const removeEconomics = useCallback(() => {
    transitionEconomics(removeLeadEconomicsEdit(economics, { rawSavedExists: economicsRawExists }));
    setShowEconomicsErrors(false);
  }, [economics, economicsRawExists, transitionEconomics]);

  const undoRemoveEconomics = useCallback(() => {
    transitionEconomics(undoRemoveLeadEconomicsEdit(economics));
  }, [economics, transitionEconomics]);

  function snapshotForm() {
    formSnapshot.current = { mql: mqlValue, rows: targetRows, economics, saved: economicsSaved };
  }

  function restoreForm() {
    const snap = formSnapshot.current;
    formSnapshot.current = null;
    if (!snap) return;
    setMqlValue(snap.mql);
    setTargetRows(snap.rows);
    setEconomics(snap.economics);
    setEconomicsSaved(snap.saved);
    setShowEconomicsErrors(false);
  }

  /** O formulário vira o critério do preset — inteiro: o que ele não tem fica vazio. */
  function fillFromPreset(judgment: JudgmentPreset["judgment"]) {
    const { types, form, economics: presetEconomics } = presetToForm(judgment, conversionTypes);
    setMqlValue(form.mql);
    setTargetRows(rowsFromTargets(form.targets, types));
    setEconomicsSaved(presetEconomics);
    setEconomics(openLeadEconomicsEdit(presetEconomics));
    setShowEconomicsErrors(false);
  }

  function choosePreset(preset: JudgmentPreset) {
    // Trocar de preset escolhido é livre (os campos estão travados); com edição própria, não.
    if (!pendingPreset && hasUnsavedChanges) {
      showWarning(t("presetSaveFirst"));
      return;
    }
    if (!pendingPreset) snapshotForm();
    setPendingPreset(preset);
    setEditingPreset(false);
    fillFromPreset(preset.judgment);
  }

  function clearPendingPreset() {
    setPendingPreset(null);
    restoreForm();
  }

  function startEditPreset(linked: JudgmentGovernor) {
    snapshotForm();
    setEditingPreset(true);
    setPresetName(linked.preset_name ?? "");
    fillFromPreset(linked.judgment);
  }

  function cancelEditPreset() {
    setEditingPreset(false);
    restoreForm();
  }

  /** Packs que não receberam (erro): o resto foi gravado, então avisa sem desfazer. */
  function warnFailedPacks(results: BulkPackJudgmentResponse["results"]) {
    const failed = results.filter((r) => r.status === "failed").length;
    if (failed > 0) showWarning(t("presetPacksFailed", { count: failed }));
  }

  /** O formulário como critério do preset; null (já avisado) se não dá. */
  function presetBodyOrWarn() {
    const built = presetBodyFromForm({ mql: mqlValue, targets }, economics.draft);
    if (built.kind === "error") {
      if (built.field === "economics") setShowEconomicsErrors(true);
      setTab(TAB_OF_FIELD[built.field]);
      showError(built.message);
      return null;
    }
    if (built.kind === "empty") {
      showWarning(t("presetEmpty"));
      return null;
    }
    return built.body;
  }

  async function createPreset() {
    const name = presetName.trim();
    if (!name) {
      showWarning(t("presetNameRequired"));
      return;
    }
    const body = presetBodyOrWarn();
    if (!body) return;
    setIsSaving(true);
    try {
      const { preset } = await api.judgmentPresets.create({ ...body, name });
      setPresets((prev) => [...prev, preset].sort((a, b) => a.name.localeCompare(b.name)));
      setNamingPreset(false);
      setPresetName("");
      choosePreset(preset);
      showSuccess(t("presetCreated", { name: preset.name, target: folderId ? "folder" : "pack" }));
    } catch (err) {
      showError(err as Error);
    } finally {
      setIsSaving(false);
    }
  }

  const presetTarget = folderId ? { folder_id: folderId } : pack ? { pack_id: pack.id } : null;

  async function unlinkPreset() {
    if (!presetTarget) return;
    setIsSaving(true);
    try {
      await api.judgmentPresets.unlink(presetTarget);
      setGovernor(null);
      setEditingPreset(false);
      showInfo(t("presetUnlinked"));
    } catch (err) {
      showError(err as Error);
    } finally {
      setIsSaving(false);
    }
  }

  async function deletePreset() {
    const id = linkedPreset?.preset_id;
    if (!id) return;
    setIsSaving(true);
    try {
      await api.judgmentPresets.remove(id);
      setPresets((prev) => prev.filter((p) => p.id !== id));
      setGovernor(null);
      setEditingPreset(false);
      showSuccess(t("presetDeleted"));
    } catch (err) {
      showError(err as Error);
    } finally {
      setIsSaving(false);
    }
  }

  function applyPackResults(results: BulkPackJudgmentResponse["results"]) {
    for (const r of results) {
      if (r.status === "updated" && r.judgment) updatePack(r.pack_id, bulkJudgmentStorePatch(r.judgment));
    }
  }

  /** Salvar com preset em jogo: usar o escolhido, ou gravar a edição do vinculado. */
  async function savePreset() {
    setIsSaving(true);
    try {
      if (editingPreset && linkedPreset?.preset_id) {
        const body = presetBodyOrWarn();
        if (!body) return;
        const res = await api.judgmentPresets.update(linkedPreset.preset_id, { ...body, name: presetName.trim() || undefined });
        applyPackResults(res.results);
        if (folderId) onFolderSaved?.();
        const packs = res.results.filter((r) => r.status === "updated").length;
        showSuccess(t("presetUpdated", { packs, folders: res.folders.length }));
        if (res.failed_folders.length > 0) showWarning(t("presetFoldersFailed", { count: res.failed_folders.length }));
        warnFailedPacks(res.results);
      } else if (pendingPreset && presetTarget) {
        const res = await api.judgmentPresets.apply(pendingPreset.id, presetTarget);
        applyPackResults(res.results);
        if (folderId) onFolderSaved?.();
        showSuccess(t("presetApplied", { name: pendingPreset.name }));
        warnFailedPacks(res.results);
      }
      onOpenChange(false);
    } catch (err) {
      showError(err as Error);
    } finally {
      setIsSaving(false);
    }
  }

  const editedPresetUsage = presets.find((p) => p.id === linkedPreset?.preset_id)?.usage;

  // Se e com o quê a chave `lead_economics` vai no save (D21) — a regra inteira é a
  // função pura, testada em leadEconomicsDraft.test.ts.
  const economicsDecision = useMemo(
    () =>
      decideLeadEconomicsPayload({
        draft: economics.draft,
        saved: economicsSaved,
        rawSavedExists: economicsRawExists,
        touched: economics.touched,
        removed: economics.removed !== null,
      }),
    [economics, economicsSaved, economicsRawExists]
  );

  // Com alteração a perder, Esc e clique fora não fecham: o cadastro inteiro sumiria
  // sem pergunta. Cancelar e o X perguntam antes de descartar (revisão P1).
  const hasUnsavedChanges =
    !!pendingPreset || isLeadEconomicsEditDirty(economics) || isPackJudgmentFormDirty(initialForm, { mql: mqlValue, targets });

  const requestClose = useCallback(() => {
    if (hasUnsavedChanges) setConfirmingDiscard(true);
    else onOpenChange(false);
  }, [hasUnsavedChanges, onOpenChange]);

  // Funções simples (sem useCallback): o diálogo só re-renderiza ao digitar, e
  // memoizar aqui exigiria esconder dependências do lint.
  async function handleBulkSave() {
    if (!bulkPacks || (bulkPacks.length === 0 && !folderId)) return;
    const built = buildBulkPackJudgmentPayload({ mql: mqlValue, targets }, initialForm, economicsDecision);
    if (built.kind === "error") {
      if (built.field === "economics") setShowEconomicsErrors(true);
      setTab(TAB_OF_FIELD[built.field]);
      showError(built.message);
      return;
    }
    if (built.kind === "empty") {
      showWarning(t("noChange"));
      return;
    }
    // Sobrescreve algo que algum pack tinha: mostra o resumo antes de gravar.
    const review = reviewBulkJudgment(bulkPacks, built.payload);
    if (review.needsConfirm) {
      setPendingBulk({ payload: built.payload, review });
      return;
    }
    await sendBulk(built.payload);
  }

  async function sendBulk(payload: BulkPackJudgmentPayload) {
    if (!bulkPacks || (bulkPacks.length === 0 && !folderId)) return;
    setIsSaving(true);
    try {
      const response = await api.analytics.updatePackJudgmentBulk({ pack_ids: bulkPacks.map((p) => p.id), ...(folderId ? { folder_id: folderId } : {}), ...payload });
      for (const result of response.results) {
        if (result.status === "updated" && result.judgment) updatePack(result.pack_id, bulkJudgmentStorePatch(result.judgment));
      }
      const names = Object.fromEntries(bulkPacks.map((p) => [p.id, p.name]));
      const summary = summarizeBulkJudgment(response.results, names);
      if (folderId && response.folder_saved !== false) onFolderSaved?.();
      if (bulkPacks.length === 0) {
        // Pasta vazia: não há pack a atualizar; o que valeu foi guardar na pasta.
        if (response.folder_saved === false) showWarning(t("folderNotSaved"));
        else showSuccess(t("folderSaved"));
        onOpenChange(false);
        return;
      }
      if (summary.failed.length > 0) {
        showError(new Error(t("bulkFailed", { headline: summary.headline, failures: summary.failed.map((f) => `${f.name} (${f.error})`).join("; ") })));
      } else if (summary.skipped.length > 0) {
        showWarning(t("bulkSkipped", { headline: summary.headline, names: listNames(summary.skipped) }));
      } else {
        showSuccess(t("bulkApplied", { headline: summary.headline }));
      }
      if (response.folder_saved === false) showWarning(t("folderNotSaved"));
      onOpenChange(false);
    } catch (err) {
      showError(err as Error);
    } finally {
      setIsSaving(false);
    }
  }

  async function handleSave() {
    if (editingPreset || pendingPreset) {
      await savePreset();
      return;
    }
    if (isBulk) {
      await handleBulkSave();
      return;
    }
    if (!pack) return;

    // Validação e montagem do payload são a função pura (packJudgmentForm.test.ts
    // prende a chave `lead_economics` AUSENTE quando a economia não mudou — D21).
    const built = buildPackJudgmentPayload({ mql: mqlValue, targets }, economicsDecision);
    if (built.kind === "error") {
      if (built.field === "economics") setShowEconomicsErrors(true);
      setTab(TAB_OF_FIELD[built.field]);
      showError(built.message);
      return;
    }
    const { payload } = built;

    setIsSaving(true);
    try {
      const response = await api.analytics.updatePackJudgment(pack.id, payload);
      const patch: Partial<AdsPack> = { mql_leadscore_min: payload.mql_leadscore_min, target_cpr: payload.target_cpr };
      if ("lead_economics" in payload) {
        // O backend devolve o documento canônico que gravou. O local passou pelo
        // mesmo validador e é o mesmo canônico — serve de reserva se a chave não vier.
        const sent = payload.lead_economics ?? null;
        const returned = response?.judgment?.lead_economics;
        patch.lead_economics = returned === undefined ? sent : (normalizeLeadEconomics(returned) ?? sent);
      }
      updatePack(pack.id, patch);
      showSuccess(t("saved"));
      onOpenChange(false);
    } catch (err) {
      showError(err as Error);
    } finally {
      setIsSaving(false);
    }
  }

  if (!pack && !isBulk) return null;

  const mqlEffect = isBulk ? bulkFieldEffect(initialForm.mql, mqlValue) : null;
  const changedTargets = isBulk ? changedBulkTargets(initialForm, { mql: mqlValue, targets }) : [];
  // Ponto na aba com alteração não salva: com as seções escondidas, é o que lembra
  // que o "Salvar" leva o que foi mexido nas outras abas também.
  const tabChanged: Record<JudgmentTab, boolean> = {
    mql: initialForm.mql.trim() !== mqlValue.trim(),
    cpr: isPackJudgmentFormDirty({ mql: "", targets: initialForm.targets }, { mql: "", targets }),
    economics: isLeadEconomicsEditDirty(economics),
  };
  const divergentHiddenTargets =
    isBulk && bulkSeed ? bulkSeed.divergent.targetKeys.filter((key) => !targetRows.some((row) => row.event === key)) : [];
  const tabTrigger = (value: JudgmentTab, label: string) => (
    <TabsTrigger value={value} className="flex-1 gap-2">
      {label}
      {tabChanged[value] ? <span className="h-1.5 w-1.5 rounded-full bg-current" aria-label={t("changed")} /> : null}
    </TabsTrigger>
  );

  return (
    // 2xl (e não lg): as tabelas de produtos e faixas da economia do lead não cabem
    // em 512px. O AppDialog já rola o corpo acima de 90vh.
    <AppDialog
      isOpen={open}
      onClose={requestClose}
      size="2xl"
      title={isBulk ? t("titleBulk") : t("title")}
      closeOnEscape={!hasUnsavedChanges}
      closeOnOverlayClick={!hasUnsavedChanges}
    >
      <div className="space-y-6">
        <header className="space-y-1">
          <h2 className="text-lg font-semibold text-foreground">{isBulk ? t("titleBulk") : t("title")}</h2>
          {isBulk ? (
            <p className="text-sm text-muted-foreground">
              {bulkPacks!.length === 0
                ? t("introFolderEmpty")
                : t.rich("introBulk", { count: packCount, names: listNames(bulkPacks!.map((p) => p.name)), b: (c) => <span className="font-medium text-foreground">{c}</span> })}
              {folderId && bulkPacks!.length > 0 ? ` ${t("folderNote")}` : null}
              {bulkGovernedCount > 0 ? ` ${t("bulkGovernedNote", { count: bulkGovernedCount })}` : null}
            </p>
          ) : (
            <p className="text-sm text-muted-foreground">
              {t.rich("intro", { name: pack!.name, b: (c) => <span className="font-medium text-foreground">{c}</span> })}
            </p>
          )}
          {presetsAvailable ? (
            <div className="space-y-2 pt-2">
              <div className="flex flex-wrap items-center gap-3">
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="picker" size="sm" className="min-w-48 justify-between font-normal" aria-label={t("presetLabel")} disabled={fieldsBusy || editingPreset}>
                      <span className={cn(!activePresetName && "text-muted-foreground")}>{activePresetName ?? t("presetNone")}</span>
                      <IconChevronDown className="h-4 w-4 text-muted-foreground" />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start">
                    {presets.length === 0 ? (
                      <p className="px-3 py-2 text-xs text-muted-foreground">{t("presetListEmpty")}</p>
                    ) : (
                      <ScrollRegion className="max-h-72">
                        {presets.map((preset) => (
                          <DropdownMenuItem key={preset.id} onClick={() => choosePreset(preset)}>
                            {preset.name}
                          </DropdownMenuItem>
                        ))}
                      </ScrollRegion>
                    )}
                    <DropdownMenuSeparator />
                    {pendingPreset ? <DropdownMenuItem onClick={clearPendingPreset}>{t("presetNone")}</DropdownMenuItem> : null}
                    <DropdownMenuItem
                      icon={<IconDeviceFloppy />}
                      onClick={() => {
                        setNamingPreset(true);
                        setPresetName("");
                      }}
                    >
                      {t("presetSaveAs")}
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
                {linkedPreset && !editingPreset ? (
                  <>
                    {linkedPreset.preset_owned ? (
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={fieldsBusy}
                        onClick={() => startEditPreset(linkedPreset)}
                      >
                        <IconPencil />
                        {t("presetEdit")}
                      </Button>
                    ) : null}
                    <Button variant="ghost" size="sm" disabled={fieldsBusy} onClick={unlinkPreset}>
                      <IconLinkOff />
                      {t("presetUnlink")}
                    </Button>
                  </>
                ) : null}
                {editingPreset ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={isSaving}
                    onClick={cancelEditPreset}
                  >
                    {t("presetCancelEdit")}
                  </Button>
                ) : null}
              </div>
              {namingPreset ? (
                <div className="flex flex-wrap items-center gap-3">
                  <Input
                    size="sm"
                    className="max-w-xs"
                    value={presetName}
                    maxLength={60}
                    placeholder={t("presetNamePlaceholder")}
                    onChange={(e) => setPresetName(e.target.value)}
                    disabled={isSaving}
                    autoFocus
                  />
                  <Button size="sm" onClick={createPreset} disabled={isSaving}>
                    {t("presetCreate")}
                  </Button>
                  <Button variant="ghost" size="sm" onClick={() => setNamingPreset(false)} disabled={isSaving}>
                    {tc("cancel")}
                  </Button>
                </div>
              ) : null}
              {editingPreset && linkedPreset ? (
                <div className="space-y-2">
                  <Input size="sm" className="max-w-xs" value={presetName} maxLength={60} aria-label={t("presetNamePlaceholder")} onChange={(e) => setPresetName(e.target.value)} disabled={isSaving} />
                  <p className="flex items-start gap-2 text-xs text-warning">
                    <IconAlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                    {t("presetEditing", { packs: editedPresetUsage?.packs ?? 0, folders: editedPresetUsage?.folders ?? 0 })}
                  </p>
                </div>
              ) : pendingPreset ? (
                <p className="text-xs text-muted-foreground">{t("presetPending", { name: pendingPreset.name, target: folderId ? "folder" : "pack" })}</p>
              ) : null}
            </div>
          ) : null}
        </header>

        <Tabs value={tab} onValueChange={(value) => setTab(value as JudgmentTab)}>
          <TabsList className="w-full">
            {tabTrigger("mql", t("tabLeadscore"))}
            {tabTrigger("cpr", t("tabCpr"))}
            {tabTrigger("economics", t("tabEconomics"))}
          </TabsList>

          {/* ── Leadscore mínimo para MQL ── */}
          <TabsContent value="mql" className="pt-4">
          <section className="space-y-2">
            <p className="text-xs text-muted-foreground">
              {t("mqlIntro")}
            </p>

            {hasSheetIntegration ? (
              <>
                <Input
                  type="number"
                  min="0"
                  step="0.1"
                  size="sm"
                  value={mqlValue}
                  onChange={(e) => handleMqlChange(e.target.value)}
                  placeholder={isBulk && bulkSeed?.divergent.mql ? t("divergent") : t("notDefined")}
                  disabled={formFrozen || mqlLocked}
                />
                {mqlLocked && lockNote ? <p className="text-xs text-muted-foreground">{lockNote}</p> : null}
                {isBulk && bulkSeed?.divergent.mql && mqlEffect === "keep" ? (
                  <p className="flex items-start gap-2 text-xs text-muted-foreground">
                    <IconInfoCircle className="mt-0.5 h-3 w-3 shrink-0" />
                    {t("mqlDiverge", { values: describeMqlValues(bulkSeed.mqlValues) })}
                  </p>
                ) : null}
                {isBulk && packsWithSheet < packCount ? (
                  <p className="flex items-start gap-2 text-xs text-muted-foreground">
                    <IconInfoCircle className="mt-0.5 h-3 w-3 shrink-0" />
                    {t("packsNoSheet", { missing: packCount - packsWithSheet })}
                  </p>
                ) : null}
                {mqlEffect === "set" ? (
                  <p className="text-xs text-muted-foreground">
                    {t("mqlSet", { value: parsedMql ?? mqlValue, count: packCount })}
                  </p>
                ) : mqlEffect === "clear" ? (
                  <p className="flex items-start gap-2 text-xs text-warning">
                    <IconAlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                    {t("mqlClear", { count: packCount })}
                  </p>
                ) : parsedMql === null && !(isBulk && bulkSeed?.divergent.mql) ? (
                  <p className="flex items-start gap-2 text-xs text-warning">
                    <IconAlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                    {t("mqlUnset", { bulk: isBulk ? "yes" : "no" })}
                  </p>
                ) : null}
              </>
            ) : (
              <p className="flex items-start gap-2 text-xs text-muted-foreground">
                <IconInfoCircle className="mt-0.5 h-3 w-3 shrink-0" />
                {t("noSheetMql", { bulk: isBulk ? "yes" : "no" })}
              </p>
            )}
          </section>
          </TabsContent>

          {/* ── CPR alvo por evento ── */}
          <TabsContent value="cpr" className="pt-4">
          <section className="space-y-3">
            <p className="text-xs text-muted-foreground">
              {t("cprIntro", { bulk: isBulk ? "yes" : "no" })}
            </p>
            {fullLock && lockNote ? <p className="text-xs text-muted-foreground">{lockNote}</p> : null}

            {conversionTypes.length === 0 ? (
              <p className="flex items-start gap-2 text-xs text-muted-foreground">
                <IconInfoCircle className="mt-0.5 h-3 w-3 shrink-0" />
                {t("noEvents", { bulk: isBulk ? "yes" : "no" })}
              </p>
            ) : (
              <div className="space-y-2">
                <TargetCprRowsEditor
                  rows={targetRows}
                  onChange={setTargetRows}
                  conversionTypes={conversionTypes}
                  disabled={formFrozen}
                  lockedEvents={lockedEvents}
                  lockedNote={lockNote}
                  eventNote={isBulk ? (event) => (bulkSeed?.divergent.targetKeys.includes(event) ? t("divergent") : undefined) : undefined}
                />
                {divergentHiddenTargets.length > 0 ? (
                  <p className="flex items-start gap-2 text-xs text-muted-foreground">
                    <IconInfoCircle className="mt-0.5 h-3 w-3 shrink-0" />
                    {t("divergentHidden", { count: divergentHiddenTargets.length, events: divergentHiddenTargets.map(formatActionTypeLabel).join(", ") })}
                  </p>
                ) : null}
                {changedTargets.length > 0 ? (
                  <p className="text-xs text-muted-foreground">
                    {t("changedTargets", { count: changedTargets.length, packs: packCount })}
                  </p>
                ) : null}
              </div>
            )}
          </section>
          </TabsContent>

          {/* ── Economia do lead ── */}
          <TabsContent value="economics" className="pt-4">
          <section className="space-y-3">
            {/* Quebra de linha em vez de espremer: em tela estreita o botão desce e o
                texto fica com a largura toda (piso de 12rem antes de quebrar). */}
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-[12rem] flex-1">
                <p className="text-xs text-muted-foreground">
                  {t("economicsIntro", { same: isBulk && economicsSaved ? "yes" : "no", count: packCount })}
                </p>
              </div>
              {hasSheetIntegration && economics.draft && !economicsLocked ? (
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  aria-label={t("removeAria")}
                  onClick={removeEconomics}
                  disabled={formFrozen}
                >
                  <IconTrash />
                  {t("remove")}
                </Button>
              ) : null}
            </div>

            {economicsLocked && lockNote ? <p className="text-xs text-muted-foreground">{lockNote}</p> : null}

            {bulkCurrency && bulkCurrency.mixed.length > 1 && hasSheetIntegration ? (
              <p className="flex items-start gap-2 text-xs text-warning">
                <IconAlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                {t("mixedCurrencies", { currencies: bulkCurrency.mixed.join(", ") })}
              </p>
            ) : null}

            {!hasSheetIntegration ? (
              <p className="flex items-start gap-2 text-xs text-muted-foreground">
                <IconInfoCircle className="mt-0.5 h-3 w-3 shrink-0" />
                {t("noSheetEconomics", { bulk: isBulk ? "yes" : "no" })}
              </p>
            ) : economicsPanel === "editor" && economics.draft ? (
              <LeadEconomicsEditor
                value={economics.draft}
                onChange={handleEconomicsChange}
                mqlLeadscoreMin={parsedMql}
                currency={currency}
                currencyFromAccount={currencyFromAccount}
                disabled={formFrozen || economicsLocked}
                showAllErrors={showEconomicsErrors}
                firstFieldRef={focusRefs.editor}
              />
            ) : economicsPanel === "removed" ? (
              // Removida nesta sessão, ainda não salva: dá para voltar atrás aqui mesmo,
              // com o que estava na tela (não o gravado).
              <StatePanel
                kind="empty"
                density="compact"
                icon={IconCalculator}
                title={t("removedTitle")}
                message={
                  economicsRawExists
                    ? isBulk
                      ? t("removedBulk")
                      : t("removedSingle")
                    : t("removedUnsaved")
                }
                action={
                  <Button ref={focusRefs.removed} variant="outline" size="sm" onClick={undoRemoveEconomics} disabled={formFrozen}>
                    {t("undo")}
                  </Button>
                }
              />
            ) : economicsPanel === "invalid" ? (
              // Gravado fora do contrato: as telas o ignoram (teto e margem somem), e
              // sem isto não haveria como limpá-lo — o editor não consegue abri-lo.
              <StatePanel
                kind="warning"
                density="compact"
                title={t("invalidTitle")}
                message={t("invalidMessage", { bulk: isBulk ? "yes" : "no" })}
                action={
                  <div className="flex flex-wrap justify-center gap-3">
                    <Button ref={focusRefs.invalid} variant="outline" size="sm" onClick={removeEconomics} disabled={formFrozen}>
                      <IconTrash />
                      {t("removeRegistry")}
                    </Button>
                    <Button variant="outline" size="sm" onClick={startEconomics} disabled={formFrozen}>
                      {t("configureAgain")}
                    </Button>
                  </div>
                }
              />
            ) : economicsDivergent ? (
              // Em massa, com cadastros diferentes entre os packs (ou só alguns com
              // cadastro): não há o que pré-preencher. Configurar substitui em todos;
              // remover apaga de todos. Sem mexer, cada pack fica com o seu.
              <StatePanel
                kind="empty"
                density="compact"
                icon={IconCalculator}
                title={t("divergentTitle")}
                message={t("divergentMessage")}
                action={
                  <div className="flex flex-wrap justify-center gap-3">
                    <Button ref={focusRefs.empty} variant="outline" size="sm" onClick={startEconomics} disabled={formFrozen}>
                      {t("configureAll")}
                    </Button>
                    <Button variant="outline" size="sm" onClick={removeEconomics} disabled={formFrozen}>
                      <IconTrash />
                      {t("removeAll")}
                    </Button>
                  </div>
                }
              />
            ) : (
              <StatePanel
                kind="empty"
                density="compact"
                icon={IconCalculator}
                title={t("unconfiguredTitle")}
                message={t("unconfiguredMessage")}
                action={
                  <Button ref={focusRefs.empty} variant="outline" size="sm" onClick={startEconomics} disabled={formFrozen}>
                    {t("configure")}
                  </Button>
                }
              />
            )}
          </section>
          </TabsContent>
        </Tabs>

        <footer className="flex justify-end gap-3 border-t border-border pt-4">
          {editingPreset ? (
            <Button variant="ghost" className="mr-auto text-destructive hover:text-destructive" onClick={() => setConfirmingPresetDelete(true)} disabled={isSaving}>
              <IconTrash />
              {t("presetDelete")}
            </Button>
          ) : null}
          <Button variant="outline" onClick={requestClose} disabled={isSaving}>
            {tc("cancel")}
          </Button>
          <Button onClick={handleSave} disabled={isSaving || (fullLock && !pendingPreset)}>
            {isSaving ? (
              <>
                <IconLoader2 className="mr-2 h-4 w-4 animate-spin" />
                {t("saving")}
              </>
            ) : editingPreset ? (
              t("presetSaveEdit")
            ) : pendingPreset ? (
              t("presetUse")
            ) : isBulk ? (
              t("applyAll", { count: packCount })
            ) : (
              t("saveConfig")
            )}
          </Button>
        </footer>
      </div>

      <BulkApplyReviewDialog
        review={pendingBulk?.review ?? null}
        packCount={packCount}
        onCancel={() => setPendingBulk(null)}
        onConfirm={() => {
          const payload = pendingBulk?.payload;
          setPendingBulk(null);
          if (payload) void sendBulk(payload);
        }}
      />

      <ConfirmDialog
        isOpen={confirmingPresetDelete}
        onClose={() => setConfirmingPresetDelete(false)}
        title={t("presetDeleteTitle")}
        message={t("presetDeleteMessage", { name: linkedPreset?.preset_name ?? "" })}
        cancelText={tc("cancel")}
        confirmText={t("presetDelete")}
        variant="destructive"
        size="sm"
        nested
        onConfirm={() => {
          setConfirmingPresetDelete(false);
          void deletePreset();
        }}
      />

      <ConfirmDialog
        isOpen={confirmingDiscard}
        onClose={() => setConfirmingDiscard(false)}
        title={t("discardTitle")}
        message={t("discardMessage", { bulk: isBulk ? "yes" : "no" })}
        cancelText={t("keepEditing")}
        confirmText={t("discard")}
        variant="destructive"
        size="sm"
        nested
        onConfirm={() => {
          setConfirmingDiscard(false);
          onOpenChange(false);
        }}
      />
    </AppDialog>
  );
}
