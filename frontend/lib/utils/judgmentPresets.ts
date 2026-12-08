/**
 * Presets de critério (migration 217): o formulário do diálogo vira o critério do preset,
 * e o preset volta para o formulário. Funções puras, para o teste prender as regras.
 *
 * O preset é o critério INTEIRO de quem o usa: o que está vazio nele fica vazio no pack
 * ou na pasta, e quem usa preset não configura critério nenhum (tudo travado).
 */

import type { JudgmentGovernor, JudgmentPreset } from "./folderJudgment";
import { normalizeLeadEconomics, type LeadEconomics } from "./leadEconomics";
import { decideLeadEconomicsPayload, type LeadEconomicsDraft } from "./leadEconomicsDraft";
import { buildPackJudgmentPayload, packJudgmentFormValues, type PackJudgmentFormValues } from "./packJudgmentForm";

/** Corpo do POST/PATCH de `/judgment-presets` (sem o nome). */
export interface PresetBody {
  mql_leadscore_min?: number;
  target_cpr?: Record<string, number>;
  lead_economics?: LeadEconomics;
}

export type PresetBodyResult =
  | { kind: "ok"; body: PresetBody }
  /** O formulário não define nada: não há o que guardar. */
  | { kind: "empty" }
  | { kind: "error"; message: string; field: "mql" | "target" | "economics" };

/**
 * Formulário → critério do preset. As MESMAS validações do save do pack. A economia vai
 * sempre que houver rascunho (no pack ela só vai quando mudou — D21; o preset precisa
 * dela inteira mesmo intocada).
 */
export function presetBodyFromForm(form: PackJudgmentFormValues, economicsDraft: LeadEconomicsDraft | null): PresetBodyResult {
  const economics = economicsDraft
    ? decideLeadEconomicsPayload({ draft: economicsDraft, saved: null, rawSavedExists: false, touched: true, removed: false })
    : ({ kind: "omit" } as const);
  const built = buildPackJudgmentPayload(form, economics);
  if (built.kind === "error") return built;
  const { mql_leadscore_min, target_cpr, lead_economics } = built.payload;
  const body: PresetBody = {};
  if (mql_leadscore_min !== null) body.mql_leadscore_min = mql_leadscore_min;
  if (target_cpr && Object.keys(target_cpr).length > 0) body.target_cpr = target_cpr;
  if (lead_economics) body.lead_economics = lead_economics;
  return Object.keys(body).length === 0 ? { kind: "empty" } : { kind: "ok", body };
}

/** Preset → o que o formulário mostra (eventos = os do pack/pasta mais os do preset). */
export function presetToForm(judgment: JudgmentPreset["judgment"], conversionTypes: readonly string[]) {
  const types = [...conversionTypes, ...Object.keys(judgment.target_cpr ?? {}).filter((t) => !conversionTypes.includes(t))];
  return {
    types,
    form: packJudgmentFormValues({ mql_leadscore_min: judgment.mql_leadscore_min ?? null, target_cpr: judgment.target_cpr ?? null }, types),
    economics: normalizeLeadEconomics(judgment.lead_economics),
  };
}

/** O preset como "quem trava" (mesma forma da pasta), para o diálogo travar os campos dele. */
export function presetGovernor(preset: Pick<JudgmentPreset, "id" | "name" | "judgment">, owned: boolean): JudgmentGovernor {
  return { folder_name: null, judgment: preset.judgment, preset_id: preset.id, preset_name: preset.name, preset_owned: owned, full: true };
}
