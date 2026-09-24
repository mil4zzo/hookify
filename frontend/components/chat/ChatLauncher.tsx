"use client";

import { useSidebar } from "@/components/layout/SidebarContext";
import { useChatStatus } from "@/lib/hooks/useChat";
import { useChatDrawerStore } from "@/lib/store/chatDrawer";
import { cn } from "@/lib/utils/cn";

/** Estrela de 4 pontas com os lados côncavos (o "brilho"), centrada em (cx, cy). */
function spark(cx: number, cy: number, r: number) {
  return `M${cx} ${cy - r}Q${cx} ${cy} ${cx + r} ${cy}Q${cx} ${cy} ${cx} ${cy + r}Q${cx} ${cy} ${cx - r} ${cy}Q${cx} ${cy} ${cx} ${cy - r}Z`;
}

/**
 * O ícone é desenhado aqui, e não tirado da biblioteca, porque cada estrela anima por
 * conta própria: a grande "respira", as pequenas piscam em tempos diferentes. Um ícone
 * de uma peça só piscaria inteiro, como uma luz de aviso — o contrário de "vivo".
 */
function SparkIcon() {
  return (
    <svg viewBox="0 0 24 24" className="chat-launcher__icon h-5 w-5" aria-hidden>
      <path className="chat-launcher__star chat-launcher__star--big" d={spark(10, 13.5, 8.5)} fill="currentColor" />
      <path className="chat-launcher__star chat-launcher__star--small" d={spark(18.5, 4.8, 3.6)} fill="currentColor" />
      <path className="chat-launcher__star chat-launcher__star--tiny" d={spark(19.5, 17, 2)} fill="currentColor" />
    </svg>
  );
}

// Larguras da Sidebar (w-64 / w-16) + o respiro de 24 px do canto.
const LEFT_OPEN = "calc(16rem + 1.5rem)";
const LEFT_COLLAPSED = "calc(4rem + 1.5rem)";

/**
 * Entrada do Analista: flutua no canto inferior esquerdo da área de conteúdo, logo
 * depois da Sidebar (acompanha quando ela recolhe). Desktop-only, como o drawer.
 *
 * O "vivo" é todo CSS (globals.css, bloco CHAT LAUNCHER) e fica abaixo do limiar de
 * incômodo: halo girando em 9 s, estrelas piscando em ciclos de 2,6–4 s, um reflexo a
 * cada ~10 s. No hover o rótulo desliza para fora — a curiosidade vira um convite com
 * nome. Respondendo (drawer fechado), o halo acelera: "estou pensando". Quem pede
 * menos movimento no sistema operacional recebe o botão parado.
 *
 * Some com o drawer aberto (o véu do drawer o cobriria) e quando o analista está
 * desligado no backend — um convite que abre "em manutenção" é pior que nenhum.
 */
export function ChatLauncher() {
  const open = useChatDrawerStore((s) => s.open);
  const openDrawer = useChatDrawerStore((s) => s.openDrawer);
  const { isCollapsed } = useSidebar();
  const { data: status } = useChatStatus(true);
  const busy = !!status?.busy;

  if (status && !status.enabled) return null;

  return (
    <div
      className={cn(
        "fixed bottom-6 z-sticky hidden transition-[left,opacity,transform] duration-300 md:block",
        open && "pointer-events-none translate-y-2 opacity-0"
      )}
      style={{ left: isCollapsed ? LEFT_COLLAPSED : LEFT_OPEN }}
    >
      <button
        type="button"
        onClick={() => openDrawer()}
        className="chat-launcher focus-inset group"
        data-busy={busy || undefined}
        aria-label={busy ? "Abrir o analista — respondendo" : "Abrir o analista"}
        tabIndex={open ? -1 : 0}
      >
        <span className="chat-launcher__aura" aria-hidden />
        <span className="chat-launcher__core btn-lit">
          <SparkIcon />
          <span className="chat-launcher__label">Pergunte ao analista</span>
        </span>
      </button>
    </div>
  );
}
