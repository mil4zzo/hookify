"use client";

import { forwardRef, useEffect, useImperativeHandle, useRef, type CSSProperties, type ReactNode, type UIEvent } from "react";

import { useScrollEdges, type ScrollAxis, type ScrollEdges } from "@/lib/hooks/useScrollEdges";
import { cn } from "@/lib/utils/cn";

/** Tamanho do véu de corte. `sm` para listas e texto; `lg` para faixa horizontal. */
export type ScrollFade = "sm" | "lg" | false;

export interface ScrollRegionProps {
  children: ReactNode;
  /** Eixo que rola. O outro fica sem rolagem. */
  axis?: ScrollAxis;
  fade?: ScrollFade;
  /**
   * - `auto` (padrão): barra normal do sistema.
   * - `gutter`: barra normal, mas a calha é reservada DOS DOIS LADOS — o que mantém
   *   o conteúdo centralizado igual ao de um vizinho que não rola.
   * - `hidden`: sem barra. Só quando o véu já diz que há mais conteúdo.
   */
  scrollbar?: "auto" | "gutter" | "hidden";
  /** Classes do elemento que rola. */
  className?: string;
  onScroll?: (e: UIEvent<HTMLDivElement>) => void;
  /** Avisa quando encosta/desencosta de uma borda (botão "ir para o fim", etc). */
  onEdgesChange?: (edges: ScrollEdges) => void;
  "aria-label"?: string;
  role?: string;
}

const FADE_PX: Record<Exclude<ScrollFade, false>, string> = { sm: "2rem", lg: "5rem" };

/**
 * Região com rolagem do app — a convenção, não uma estilização por tela.
 *
 * Existe porque o mesmo desenho estava sendo refeito à mão: 40 arquivos rolam
 * conteúdo, e o véu de corte aparecia em quatro deles, dois com o código idêntico
 * (Kanban e Oportunidades), cada um com a sua lógica de `ResizeObserver`.
 *
 * Duas responsabilidades SEPARADAS, porque elas não andam juntas:
 * - `fade`: o véu que diz "tem mais conteúdo além da borda". Só aparece na borda que
 *   de fato corta conteúdo — véu fixo mente quando a lista é curta.
 * - `scrollbar`: esconder ou não a barra. Esconder é escolha de quem desenha a tela,
 *   e não pode vir de brinde junto com o véu (era o que a antiga `.scroll-faded` fazia).
 *
 * O véu é MÁSCARA, não camada colorida: máscara revela o que está atrás, então a
 * mesma região serve sobre página, cartão ou painel sem ninguém precisar acertar a cor
 * do degradê — e acertar essa cor era o erro fácil de cometer.
 */
export const ScrollRegion = forwardRef<HTMLDivElement, ScrollRegionProps>(function ScrollRegion(
  { children, axis = "y", fade = "sm", scrollbar = "auto", className, onScroll, onEdgesChange, ...rest },
  ref
) {
  const innerRef = useRef<HTMLDivElement>(null);
  useImperativeHandle(ref, () => innerRef.current as HTMLDivElement, []);
  const edges = useScrollEdges(innerRef, axis);

  // O aviso sai em EFEITO: avisar durante o render é efeito colateral em render, que
  // o modo estrito do React executa duas vezes e o modo concorrente pode descartar.
  const onEdgesChangeRef = useRef(onEdgesChange);
  onEdgesChangeRef.current = onEdgesChange;
  useEffect(() => {
    onEdgesChangeRef.current?.({ atStart: edges.atStart, atEnd: edges.atEnd, scrollable: edges.scrollable });
  }, [edges.atStart, edges.atEnd, edges.scrollable]);

  const tamanho = fade ? FADE_PX[fade] : "0px";
  const style = fade
    ? ({
        "--scroll-fade-start": edges.atStart ? "0px" : tamanho,
        "--scroll-fade-end": edges.atEnd ? "0px" : tamanho,
      } as CSSProperties)
    : undefined;

  return (
    <div
      ref={innerRef}
      onScroll={onScroll}
      style={style}
      className={cn(
        axis === "y" ? "overflow-y-auto" : "overflow-x-auto",
        fade && (axis === "y" ? "scroll-fade-y" : "scroll-fade-x"),
        scrollbar === "hidden" && "scrollbar-hidden",
        scrollbar === "gutter" && "[scrollbar-gutter:stable_both-edges]",
        className
      )}
      {...rest}
    >
      {children}
    </div>
  );
});
