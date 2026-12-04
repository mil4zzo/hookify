import { test } from "node:test";
import assert from "node:assert/strict";
import { readManagerLinkRules, readManagerLinkScope, readManagerLinkTab } from "@/lib/manager/managerLink";

// A URL como o backend monta (manager_link.py), com o nome que tem parêntese e espaço.
const URL_CHAT =
  "packs=p1%2Cp2&inicio=2026-11-01&fim=2026-11-30&tab=por-conjunto&evento=action%3Alead&regras=" +
  encodeURIComponent(JSON.stringify([
    { field: "campaign_name", operator: "contains", value: "Black (BF)" },
    { field: "lead_margin_status", operator: "has_any", value: ["loss"] },
    { field: "lead_margin", operator: ">", value: 10 }, // número cru: fora da forma, sai
  ]));

test("link do chat: packs, período, evento, aba e regras", () => {
  const p = new URLSearchParams(URL_CHAT);
  assert.deepEqual(readManagerLinkScope(p), { packIds: ["p1", "p2"], range: { start: "2026-11-01", end: "2026-11-30" }, actionType: "action:lead" });
  assert.equal(readManagerLinkTab(p), "por-conjunto");
  assert.deepEqual(readManagerLinkRules(p), [
    { id: "campaign_name", operator: "contains", value: "Black (BF)" },
    { id: "lead_margin_status", operator: "has_any", value: ["loss"] },
  ]);
});

test("sem packs não é link do chat; data torta não vira período; JSON torto não derruba", () => {
  const busca = new URLSearchParams("filter=ad_name&value=x&tab=por-anuncio");
  assert.equal(readManagerLinkScope(busca), null);
  assert.equal(readManagerLinkTab(busca), null);
  const torto = new URLSearchParams("packs=p1&inicio=ontem&fim=2026-11-30&tab=xyz&regras={");
  assert.equal(readManagerLinkScope(torto)?.range, null);
  assert.equal(readManagerLinkTab(torto), null);
  assert.deepEqual(readManagerLinkRules(torto), []);
});
