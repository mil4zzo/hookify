import test from "node:test";
import assert from "node:assert/strict";

import { attachScrollEdges, scrollEdgesOf, type ScrollEdges, type ScrollMetrics } from "../useScrollEdges";

function metricas(p: Partial<ScrollMetrics>): ScrollMetrics {
  return { scrollTop: 0, scrollLeft: 0, scrollHeight: 0, scrollWidth: 0, clientHeight: 0, clientWidth: 0, ...p };
}

test("lista que cabe inteira não tem borda a sinalizar", () => {
  const e = scrollEdgesOf(metricas({ scrollHeight: 300, clientHeight: 300 }));
  assert.deepEqual(e, { atStart: true, atEnd: true, scrollable: false });
  // 2 px de sobra é arredondamento de tela, não conteúdo escondido
  assert.equal(scrollEdgesOf(metricas({ scrollHeight: 302, clientHeight: 300 })).scrollable, false);
});

test("topo, meio e fim de uma lista que rola", () => {
  const alta = { scrollHeight: 1000, clientHeight: 300 };
  assert.deepEqual(scrollEdgesOf(metricas({ ...alta, scrollTop: 0 })), { atStart: true, atEnd: false, scrollable: true });
  assert.deepEqual(scrollEdgesOf(metricas({ ...alta, scrollTop: 400 })), { atStart: false, atEnd: false, scrollable: true });
  assert.deepEqual(scrollEdgesOf(metricas({ ...alta, scrollTop: 700 })), { atStart: false, atEnd: true, scrollable: true });
  // meio pixel de folga: sem a tolerância, "está no fim" piscaria a cada evento
  assert.equal(scrollEdgesOf(metricas({ ...alta, scrollTop: 697 })).atEnd, true);
});

test("eixo x lê largura, não altura", () => {
  const larga = { scrollWidth: 900, clientWidth: 300, scrollHeight: 100, clientHeight: 100 };
  assert.equal(scrollEdgesOf(metricas({ ...larga, scrollLeft: 0 }), "x").atStart, true);
  assert.equal(scrollEdgesOf(metricas({ ...larga, scrollLeft: 600 }), "x").atEnd, true);
  // no eixo y esse mesmo elemento não rola
  assert.equal(scrollEdgesOf(metricas({ ...larga, scrollLeft: 600 }), "y").scrollable, false);
});

/** Elemento de mentira com o mínimo que o mecanismo toca. */
function elementoFalso(m: Partial<ScrollMetrics>) {
  const listeners: Array<{ tipo: string; fn: () => void }> = [];
  const observados: unknown[] = [];
  const el = {
    ...metricas(m),
    firstElementChild: { tag: "conteudo" },
    addEventListener(tipo: string, fn: () => void) {
      listeners.push({ tipo, fn });
    },
    removeEventListener(_tipo: string, fn: () => void) {
      const i = listeners.findIndex((l) => l.fn === fn);
      if (i >= 0) listeners.splice(i, 1);
    },
  };
  return { el: el as unknown as HTMLElement, listeners, observados };
}

test("mede ao ligar, a cada rolagem, e avisa só quando a borda MUDA", () => {
  const vistos: ScrollEdges[] = [];
  const { el, listeners } = elementoFalso({ scrollHeight: 1000, clientHeight: 300 });
  const desligar = attachScrollEdges(el, "y", (e) => vistos.push(e));

  assert.equal(vistos.length, 1, "mede assim que liga, sem esperar rolagem");
  assert.deepEqual(vistos[0], { atStart: true, atEnd: false, scrollable: true });

  const rolar = (top: number) => {
    (el as unknown as ScrollMetrics).scrollTop = top;
    listeners.filter((l) => l.tipo === "scroll").forEach((l) => l.fn());
  };

  rolar(400);
  assert.equal(vistos.length, 2, "saiu do topo: a borda mudou");
  rolar(450);
  assert.equal(vistos.length, 2, "ainda no meio: nada mudou, ninguém re-renderiza");
  rolar(700);
  assert.deepEqual(vistos[2], { atStart: false, atEnd: true, scrollable: true });

  desligar();
  assert.equal(listeners.filter((l) => l.tipo === "scroll").length, 0, "solta o listener ao desligar");
});
