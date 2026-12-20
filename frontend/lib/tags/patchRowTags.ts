import type { RankingsRowTag, TagItem } from "@/lib/api/schemas";

/**
 * Como o cache de rankings acompanha uma marcação, sem ida ao servidor.
 *
 * A marcação é do (pack, criativo) e a linha do Manager mostra a UNIÃO das tags dos
 * packs dela (`rowPackIds`). Marcar aparece se algum pack da linha foi alcançado;
 * desmarcar só some quando TODOS os packs da linha foram alcançados — senão sobra um
 * pack com a tag e a união ainda a mostra (o refetch acerta o resto).
 */
export function applyAssignToRow(
  current: RankingsRowTag[],
  adName: string,
  rowPackIds: string[],
  op: { tags: TagItem[]; adNames: string[]; packIds: string[] },
): RankingsRowTag[] {
  if (!op.adNames.includes(adName) || !rowPackIds.some((p) => op.packIds.includes(p))) return current;
  const missing = op.tags.filter((t) => !current.some((c) => c.id === t.id));
  if (missing.length === 0) return current;
  return [...current, ...missing.map((t) => ({ id: t.id, name: t.name, color: t.color }))].sort((a, b) =>
    a.name.localeCompare(b.name),
  );
}

export function applyUnassignToRow(
  current: RankingsRowTag[],
  adName: string,
  rowPackIds: string[],
  op: { tags: TagItem[]; adNames: string[]; packIds: string[] },
): RankingsRowTag[] {
  if (!op.adNames.includes(adName) || rowPackIds.length === 0 || !rowPackIds.every((p) => op.packIds.includes(p))) {
    return current;
  }
  const removing = new Set(op.tags.map((t) => t.id));
  const next = current.filter((t) => !removing.has(t.id));
  return next.length === current.length ? current : next;
}
