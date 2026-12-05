/**
 * Link "Ver no Manager" do chat (montado em backend/app/services/chat/manager_link.py):
 * `/manager?packs=a,b&inicio=…&fim=…&evento=…&tab=…&regras={logic,conditions}`.
 * Sem `packs` não é link do chat e nada aqui vale.
 */
import type { RuleNode, RuleTree } from "@/lib/rules/types";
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

/** Valor que o motor de regra aceita numa folha vinda da URL. */
function isLeafValue(v: unknown): v is string | number | string[] | null {
  return v === null || typeof v === "string" || typeof v === "number" || (Array.isArray(v) && v.every((x) => typeof x === "string"));
}

/**
 * A árvore do motor de regra ({logic, conditions: [folha | grupo]}), com E/OU e grupos. A
 * URL vem de fora: o que não tiver a forma certa é descartado (grupo que esvazia também), e
 * cada nó ganha um id, que a árvore da tela exige.
 */
export function readManagerLinkRules(params: Params): RuleTree | null {
  if (!params.get("packs")) return null;
  let raw: unknown;
  try {
    raw = JSON.parse(params.get("regras") ?? "null");
  } catch {
    return null;
  }
  let n = 0;
  const nodes = (list: unknown): RuleNode[] =>
    (Array.isArray(list) ? list : []).flatMap((item: unknown): RuleNode[] => {
      if (!item || typeof item !== "object") return [];
      const r = item as Record<string, unknown>;
      const id = `url_${n++}`;
      if (r.type === "group") {
        const conditions = nodes(r.conditions);
        return conditions.length ? [{ id, type: "group", logic: r.logic === "OR" ? "OR" : "AND", conditions }] : [];
      }
      return r.type === "condition" && typeof r.field === "string" && typeof r.operator === "string" && isLeafValue(r.value)
        ? [{ id, type: "condition", field: r.field, operator: r.operator, value: r.value }]
        : [];
    });
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const tree = raw as { logic?: unknown; conditions?: unknown };
  const conditions = nodes(tree.conditions);
  return conditions.length ? { logic: tree.logic === "OR" ? "OR" : "AND", conditions } : null;
}
