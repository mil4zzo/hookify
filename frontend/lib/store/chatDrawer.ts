import { create } from 'zustand'

/**
 * Estado do drawer do Chat Analista (design 6.6). NÃO persistido de propósito:
 * o drawer abre sempre fechado e no vazio — numa máquina compartilhada de
 * agência, a conversa de um login não pode aparecer para o seguinte.
 *
 * `conversationId === null` = "Nova conversa": o cabeçalho segue o topbar ao
 * vivo e a conversa só é criada no backend na primeira mensagem.
 */
interface ChatDrawerState {
  open: boolean
  fullscreen: boolean
  conversationId: string | null
  /** A coluna de conversas recolhida, como nos chats de referência. Volta pelo botão
   * à esquerda do título. */
  listCollapsed: boolean
  /** Modelo escolhido no seletor; null = o padrão do backend. Vale para a sessão (não
   * persiste, pela mesma razão do resto do drawer). */
  model: string | null
}

interface ChatDrawerActions {
  openDrawer: (conversationId?: string | null) => void
  closeDrawer: () => void
  setOpen: (open: boolean) => void
  toggleFullscreen: () => void
  selectConversation: (conversationId: string | null) => void
  toggleListCollapsed: () => void
  setModel: (model: string | null) => void
}

export type ChatDrawerStore = ChatDrawerState & ChatDrawerActions

export const useChatDrawerStore = create<ChatDrawerStore>()((set) => ({
  open: false,
  fullscreen: false,
  conversationId: null,
  listCollapsed: false,
  model: null,
  openDrawer: (conversationId) =>
    set((s) => ({ open: true, conversationId: conversationId === undefined ? s.conversationId : conversationId })),
  closeDrawer: () => set({ open: false }),
  setOpen: (open) => set({ open }),
  toggleFullscreen: () => set((s) => ({ fullscreen: !s.fullscreen })),
  selectConversation: (conversationId) => set({ conversationId }),
  toggleListCollapsed: () => set((s) => ({ listCollapsed: !s.listCollapsed })),
  setModel: (model) => set({ model }),
}))
