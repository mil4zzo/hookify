"use client";

import { ReactNode } from "react";

import { ScrollRegion } from "@/components/common/ScrollRegion";

interface KanbanScrollContainerProps {
  children: ReactNode;
  /** Largura aproximada de cada item (compatibilidade; não usado). */
  itemWidth?: number;
  /** Número de itens para rolar por vez (compatibilidade; não usado). */
  scrollItems?: number;
  /** Classe CSS adicional para o container */
  className?: string;
}

/**
 * Kanban com rolagem horizontal. A medição das bordas, o véu de corte e o esconder da
 * barra vêm do <ScrollRegion>, a convenção do app — antes isto era um ResizeObserver
 * próprio mais dois degradês à mão, iguais aos do OpportunityWidget.
 */
export function KanbanScrollContainer({ children, className }: KanbanScrollContainerProps) {
  return (
    <ScrollRegion axis="x" fade="lg" scrollbar="hidden" className={`w-full scroll-smooth ${className || ""}`}>
      {children}
    </ScrollRegion>
  );
}
