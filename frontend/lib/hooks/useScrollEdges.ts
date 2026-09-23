"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type ScrollAxis = "y" | "x";

export interface ScrollEdges {
  /** Encostado no começo (topo, ou esquerda no eixo x). */
  atStart: boolean;
  /** Encostado no fim (base, ou direita). */
  atEnd: boolean;
  /** Há mais conteúdo do que cabe — quando falso, não há borda a sinalizar. */
  scrollable: boolean;
}

/** O que o elemento precisa ter para ser medido (o teste passa um objeto simples). */
export interface ScrollMetrics {
  scrollTop: number;
  scrollLeft: number;
  scrollHeight: number;
  scrollWidth: number;
  clientHeight: number;
  clientWidth: number;
}

export const NO_EDGES: ScrollEdges = { atStart: true, atEnd: true, scrollable: false };

/**
 * Folga em pixels: sem ela, meio pixel de arredondamento (zoom, densidade de tela)
 * faz "está no fim" piscar entre verdadeiro e falso a cada evento de rolagem.
 */
export const EDGE_TOLERANCE = 4;

/** Função PURA: mesma entrada, mesma saída — é o que o teste exercita. */
export function scrollEdgesOf(el: ScrollMetrics, axis: ScrollAxis = "y", tolerance = EDGE_TOLERANCE): ScrollEdges {
  const pos = axis === "y" ? el.scrollTop : el.scrollLeft;
  const total = axis === "y" ? el.scrollHeight : el.scrollWidth;
  const visivel = axis === "y" ? el.clientHeight : el.clientWidth;
  const sobra = total - visivel;
  if (sobra <= tolerance) return NO_EDGES;
  return { atStart: pos <= tolerance, atEnd: pos >= sobra - tolerance, scrollable: true };
}

function iguais(a: ScrollEdges, b: ScrollEdges): boolean {
  return a.atStart === b.atStart && a.atEnd === b.atEnd && a.scrollable === b.scrollable;
}

/**
 * Liga a medição a um elemento e devolve a função de soltar.
 *
 * Observa TRÊS coisas, e cada uma pega um caso que as outras não pegam:
 * - `scroll`: a pessoa rolou;
 * - redimensionar o PRÓPRIO elemento: a janela mudou, o painel abriu;
 * - redimensionar o CONTEÚDO: chegou mensagem, a lista cresceu — aqui o elemento não
 *   muda de tamanho, só o que está dentro, e sem isto a borda de baixo continuaria
 *   dizendo "acabou" com conteúdo novo escondido.
 */
export function attachScrollEdges(
  el: HTMLElement,
  axis: ScrollAxis,
  onChange: (edges: ScrollEdges) => void,
  tolerance = EDGE_TOLERANCE
): () => void {
  let ultimo: ScrollEdges | null = null;
  const medir = () => {
    const agora = scrollEdgesOf(el, axis, tolerance);
    if (ultimo && iguais(ultimo, agora)) return;   // não re-renderiza à toa a cada pixel
    ultimo = agora;
    onChange(agora);
  };

  el.addEventListener("scroll", medir, { passive: true });
  const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(medir) : null;
  observer?.observe(el);
  const conteudo = el.firstElementChild;
  if (conteudo) observer?.observe(conteudo);
  medir();

  return () => {
    el.removeEventListener("scroll", medir);
    observer?.disconnect();
  };
}

/** Versão React do mecanismo acima, para quem já tem o `ref` do elemento que rola. */
export function useScrollEdges<T extends HTMLElement>(ref: React.RefObject<T | null>, axis: ScrollAxis = "y") {
  const [edges, setEdges] = useState<ScrollEdges>(NO_EDGES);
  const edgesRef = useRef<ScrollEdges>(NO_EDGES);
  const aplicar = useCallback((e: ScrollEdges) => {
    edgesRef.current = e;
    setEdges(e);
  }, []);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    return attachScrollEdges(el, axis, aplicar);
  }, [ref, axis, aplicar]);

  /** O valor mais recente SEM esperar o render — para decisões dentro de efeitos. */
  return { ...edges, edgesRef };
}
