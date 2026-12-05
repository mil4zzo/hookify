/**
 * A ordem dos tempos de espera (migrations 159 e 199): banco < backend < navegador.
 * Se o navegador desistir antes do backend, o usuário vê erro enquanto o banco ainda
 * trabalha — e um novo clique empilha outra consulta pesada.
 */
import test from "node:test";
import assert from "node:assert/strict";
import { ANALYTICS_REQUEST_TIMEOUT_MS } from "../limits";

// Espelho de backend/app/core/config.py (MIN_POSTGREST_READ_TIMEOUT_SECONDS = 20 + 5).
const BACKEND_MANAGER_TIMEOUT_MS = 25_000;
// Espelho de DB_SLOT_ACQUIRE_TIMEOUT_S: fila do backend ANTES de chamar o banco.
const BACKEND_QUEUE_TIMEOUT_MS = 20_000;

test("o navegador espera a fila do backend mais a chamada ao banco", () => {
  assert.ok(ANALYTICS_REQUEST_TIMEOUT_MS > BACKEND_QUEUE_TIMEOUT_MS + BACKEND_MANAGER_TIMEOUT_MS);
});

test("e não fica nos 2 minutos genéricos", () => {
  assert.ok(ANALYTICS_REQUEST_TIMEOUT_MS < 120_000);
});
