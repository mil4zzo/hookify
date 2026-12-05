import { test } from "node:test";
import assert from "node:assert/strict";
import { readManagerLinkRules, readManagerLinkScope, readManagerLinkTab } from "@/lib/manager/managerLink";

const leaf = (field: string, operator: string, value: unknown) => ({ type: "condition", field, operator, value });

// A URL como o backend monta (manager_link.py), com o nome que tem parêntese e espaço.
const URL_CHAT =
  "packs=p1%2Cp2&inicio=2026-11-01&fim=2026-11-30&tab=por-conjunto&evento=action%3Alead&regras=" +
  encodeURIComponent(JSON.stringify({
    logic: "AND",
    conditions: [
      leaf("campaign_name", "contains", "Black (BF)"),
      { type: "group", logic: "OR", conditions: [leaf("spend", "<", "100"), leaf("spend", ">", "200"), leaf("hook", ">", { x: 1 })] },
      { type: "group", logic: "OR", conditions: [leaf("ctr", ">", true)] }, // esvazia: sai inteiro
      leaf("lead_margin_status", "has_any", ["loss"]),
    ],
  }));

test("link do chat: packs, período, evento, aba e a árvore com E/OU", () => {
  const p = new URLSearchParams(URL_CHAT);
  assert.deepEqual(readManagerLinkScope(p), { packIds: ["p1", "p2"], range: { start: "2026-11-01", end: "2026-11-30" }, actionType: "action:lead" });
  assert.equal(readManagerLinkTab(p), "por-conjunto");
  assert.deepEqual(readManagerLinkRules(p), {
    logic: "AND",
    conditions: [
      { id: "url_0", type: "condition", field: "campaign_name", operator: "contains", value: "Black (BF)" },
      {
        id: "url_1", type: "group", logic: "OR",
        conditions: [
          { id: "url_2", type: "condition", field: "spend", operator: "<", value: "100" },
          { id: "url_3", type: "condition", field: "spend", operator: ">", value: "200" },
        ],
      },
      { id: "url_7", type: "condition", field: "lead_margin_status", operator: "has_any", value: ["loss"] },
    ],
  });
});

test("sem packs não é link do chat; data torta não vira período; JSON torto não derruba", () => {
  const busca = new URLSearchParams("filter=ad_name&value=x&tab=por-anuncio");
  assert.equal(readManagerLinkScope(busca), null);
  assert.equal(readManagerLinkTab(busca), null);
  assert.equal(readManagerLinkRules(busca), null);
  const torto = new URLSearchParams("packs=p1&inicio=ontem&fim=2026-11-30&tab=xyz&regras={");
  assert.equal(readManagerLinkScope(torto)?.range, null);
  assert.equal(readManagerLinkTab(torto), null);
  assert.equal(readManagerLinkRules(torto), null);
  assert.equal(readManagerLinkRules(new URLSearchParams("packs=p1&regras=" + encodeURIComponent("[1,2]"))), null);
});
