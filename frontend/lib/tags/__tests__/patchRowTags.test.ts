/**
 * Marcação de tag é do (pack, criativo) — o cache da linha acompanha só o que o
 * servidor de fato mudou (migration 219).
 */
import test from "node:test";
import assert from "node:assert/strict";
import type { TagItem } from "@/lib/api/schemas";
import { applyAssignToRow, applyUnassignToRow } from "../patchRowTags";

const tag = (id: string, name: string): TagItem =>
  ({ id, name, slug: name.toLowerCase(), color: "chart1", created_at: "", usage_count: 0 }) as TagItem;
const A = tag("a", "Aprovado");
const B = tag("b", "Escala");
const chip = (t: TagItem) => ({ id: t.id, name: t.name, color: t.color });

test("marcar: linha de outro pack não recebe a tag", () => {
  const current = [chip(B)];
  const out = applyAssignToRow(current, "AD01", ["P2"], { tags: [A], adNames: ["AD01"], packIds: ["P1"] });
  assert.equal(out, current);
});

test("marcar: criativo de outro nome não recebe a tag", () => {
  const current: ReturnType<typeof chip>[] = [];
  const out = applyAssignToRow(current, "AD02", ["P1"], { tags: [A], adNames: ["AD01"], packIds: ["P1"] });
  assert.equal(out, current);
});

test("marcar: linha com dois packs recebe se um deles foi marcado, e mantém ordem por nome", () => {
  const out = applyAssignToRow([chip(B)], "AD01", ["P1", "P2"], { tags: [A], adNames: ["AD01"], packIds: ["P1"] });
  assert.deepEqual(out.map((t) => t.name), ["Aprovado", "Escala"]);
});

test("marcar: tag que a linha já tem devolve o mesmo array (sem re-render)", () => {
  const current = [chip(A)];
  const out = applyAssignToRow(current, "AD01", ["P1"], { tags: [A], adNames: ["AD01"], packIds: ["P1"] });
  assert.equal(out, current);
});

test("desmarcar: só some quando TODOS os packs da linha foram desmarcados", () => {
  const current = [chip(A), chip(B)];
  const op = { tags: [A], adNames: ["AD01"], packIds: ["P1"] };
  assert.equal(applyUnassignToRow(current, "AD01", ["P1", "P2"], op), current);
  const out = applyUnassignToRow(current, "AD01", ["P1"], op);
  assert.deepEqual(out.map((t) => t.id), ["b"]);
});

test("desmarcar: linha sem packs conhecidos não é tocada", () => {
  const current = [chip(A)];
  const out = applyUnassignToRow(current, "AD01", [], { tags: [A], adNames: ["AD01"], packIds: ["P1"] });
  assert.equal(out, current);
});
