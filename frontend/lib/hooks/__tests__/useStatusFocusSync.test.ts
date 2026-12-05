/**
 * O status-sync não pode derrubar a carga do Manager em voo (2026-12-05): invalidar no
 * meio a cancela e recomeça do zero — na carga fria, 15 s de disco jogados fora.
 */
import test from "node:test";
import assert from "node:assert/strict";
import { esperarCargaTerminar } from "../useStatusFocusSync";

test("espera a carga em voo terminar antes de seguir", async () => {
  let emVoo = 3;
  const dormidas: number[] = [];
  await esperarCargaTerminar(() => emVoo, async (ms) => { dormidas.push(ms); emVoo -= 1; });
  assert.equal(emVoo, 0);
  assert.equal(dormidas.length, 3);
});

test("sem carga em voo, segue na hora", async () => {
  let dormiu = false;
  await esperarCargaTerminar(() => 0, async () => { dormiu = true; });
  assert.equal(dormiu, false);
});

test("carga presa não segura o sync para sempre", async () => {
  const inicio = Date.now();
  await esperarCargaTerminar(() => 1, async () => { await new Promise((r) => setTimeout(r, 5)); }, 50);
  assert.ok(Date.now() - inicio < 1000);
});
