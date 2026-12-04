/**
 * Link "Ver no Manager" do chat (montado em backend/app/services/chat/manager_link.py):
 * `/manager?packs=a,b&inicio=…&fim=…&evento=…&tab=…&regras=[{field,operator,value}]`.
 * Sem `packs` não é link do chat e nada aqui vale.
 */
import type { ManagerTab } from "@/lib/utils/mapRankingRow";

const TABS: ReadonlySet<string> = new Set(["individual", "por-anuncio", "por-conjunto", "por-campanha"]);
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

type Params = Pick<URLSearchParams, "get">;

export interface ManagerLinkScope {
  packIds: string[];
  range: { start: string; end: string } | null;
  actionType: string | null;
}

export function readManagerLinkScope(params: Params): ManagerLinkScope | null {
  const packIds = (params.get("packs") ?? "").split(",").filter(Boolean);
  if (packIds.length === 0) return null;
  const start = params.get("inicio") ?? "";
  const end = params.get("fim") ?? "";
  return {
    packIds,
    range: ISO_DATE.test(start) && ISO_DATE.test(end) ? { start, end } : null,
    actionType: params.get("evento") || null,
  };
}

export function readManagerLinkTab(params: Params): ManagerTab | null {
  const tab = params.get("tab");
  return params.get("packs") && tab && TABS.has(tab) ? (tab as ManagerTab) : null;
}

/** Folhas do motor de regra; o que não tiver a forma certa é descartado (a URL vem de fora). */
export function readManagerLinkRules(params: Params): Array<{ id: string; operator: string; value: string | string[] }> {
  if (!params.get("packs")) return [];
  let raw: unknown;
  try {
    raw = JSON.parse(params.get("regras") ?? "[]");
  } catch {
    return [];
  }
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((r) => {
    const ok =
      r && typeof r.field === "string" && typeof r.operator === "string" &&
      (typeof r.value === "string" || (Array.isArray(r.value) && r.value.every((v: unknown) => typeof v === "string")));
    return ok ? [{ id: r.field as string, operator: r.operator as string, value: r.value as string | string[] }] : [];
  });
}
