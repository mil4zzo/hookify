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
  /** No modo drawer, a lista de conversas ocupa o corpo até uma ser escolhida. */
  view: 'chat' | 'list'
}

interface ChatDrawerActions {
  openDrawer: (conversationId?: string | null) => void
  closeDrawer: () => void
  setOpen: (open: boolean) => void
  toggleFullscreen: () => void
  selectConversation: (conversationId: string | null) => void
  showList: () => void
  showChat: () => void
}

export type ChatDrawerStore = ChatDrawerState & ChatDrawerActions

export const useChatDrawerStore = create<ChatDrawerStore>()((set) => ({
  open: false,
  fullscreen: false,
  conversationId: null,
  view: 'chat',
  openDrawer: (conversationId) =>
    set((s) => ({ open: true, view: 'chat', conversationId: conversationId === undefined ? s.conversationId : conversationId })),
  closeDrawer: () => set({ open: false }),
  setOpen: (open) => set({ open }),
  toggleFullscreen: () => set((s) => ({ fullscreen: !s.fullscreen, view: 'chat' })),
  selectConversation: (conversationId) => set({ conversationId, view: 'chat' }),
  showList: () => set({ view: 'list' }),
  showChat: () => set({ view: 'chat' }),
}))
