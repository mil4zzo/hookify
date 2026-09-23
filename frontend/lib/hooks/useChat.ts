"use client"

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api/endpoints'
import type { ChatConversation, ChatMessage, ChatMessagesResponse, ChatSendMessageResponse, ChatStatusResponse } from '@/lib/api/schemas'
import { hasPendingMessage } from '@/lib/chat/format'

/**
 * Transporte do Chat Analista: job + polling (design dec. 14). O POST devolve
 * 202 com a linha `pending` do assistente; enquanto houver `pending` no
 * histórico, a query das mensagens refaz a cada 1,5 s. Fechar o drawer não
 * cancela nada — a resposta estará gravada ao voltar.
 */
export const CHAT_POLL_INTERVAL_MS = 1500
/** Janela extra de polling depois da resposta, esperando o título. */
export const TITLE_WAIT_MS = 25_000

/**
 * O título é escrito por um modelo à parte, DEPOIS de a resposta estar gravada (1–3 s
 * com o Luna). Sem esta janela o polling parava no fim da resposta e o título só
 * chegava no próximo foco da janela — a lista lateral ficava em "Nova conversa".
 * O teto cobre o do backend, que desiste em 20 s e grava o título de reserva.
 */
export function waitingForTitle(data: ChatMessagesResponse): boolean {
  if (data.conversation?.title) return false
  const last = [...data.messages].reverse().find((m) => m.role === 'assistant' && m.completed_at)
  const done = Date.parse(last?.completed_at || '')
  return Number.isFinite(done) && Date.now() - done < TITLE_WAIT_MS
}

export const chatKeys = {
  all: ['chat'] as const,
  status: ['chat', 'status'] as const,
  conversations: ['chat', 'conversations'] as const,
  messages: (conversationId: string) => ['chat', 'messages', conversationId] as const,
}

export function useChatStatus(enabled: boolean) {
  return useQuery<ChatStatusResponse>({
    queryKey: chatKeys.status,
    queryFn: ({ signal }) => api.chat.status({ signal }),
    enabled,
    staleTime: 15_000,
    refetchOnWindowFocus: false,
    // enquanto ha resposta em andamento, o ponto do icone precisa apagar sozinho
    refetchInterval: (query) => (query.state.data?.busy ? 5_000 : false),
  })
}

export function useChatConversations(enabled: boolean) {
  return useQuery<{ conversations: ChatConversation[] }>({
    queryKey: chatKeys.conversations,
    queryFn: ({ signal }) => api.chat.listConversations({ signal }),
    enabled,
    staleTime: 10_000,
    refetchOnWindowFocus: false,
  })
}

export function useChatMessages(conversationId: string | null, enabled: boolean) {
  return useQuery<ChatMessagesResponse>({
    queryKey: chatKeys.messages(conversationId ?? '__none__'),
    queryFn: ({ signal }) => api.chat.listMessages(conversationId as string, { signal }),
    enabled: enabled && !!conversationId,
    staleTime: 0,
    refetchOnWindowFocus: true,
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data) return false
      return hasPendingMessage(data.messages) || waitingForTitle(data) ? CHAT_POLL_INTERVAL_MS : false
    },
  })
}

export interface SendChatMessageInput {
  /** Conversa existente, ou `null` para criar uma com o setup abaixo. */
  conversationId: string | null
  text: string
  /** Modelo escolhido no seletor; null/ausente = o padrão do backend. */
  model?: string | null
  setup: {
    packIds: string[]
    actionType: string | null
    focusStart: string
    focusStop: string
  }
}

export interface SendChatMessageResult {
  conversationId: string
  created: ChatConversation | null
  response: ChatSendMessageResponse
}

/**
 * Cria a conversa (se preciso) e envia a pergunta. O histórico local ganha a
 * pergunta + a linha `pending` na hora (sem esperar o próximo poll).
 */
export function useSendChatMessage() {
  const qc = useQueryClient()
  return useMutation<SendChatMessageResult, unknown, SendChatMessageInput>({
    mutationFn: async ({ conversationId, text, setup, model }) => {
      let id = conversationId
      let created: ChatConversation | null = null
      if (!id) {
        const res = await api.chat.createConversation({
          pack_ids: setup.packIds,
          action_type: setup.actionType,
          focus_date_start: setup.focusStart,
          focus_date_stop: setup.focusStop,
        })
        created = res.conversation
        id = res.conversation.id
      }
      const response = await api.chat.sendMessage(id, text, model)
      return { conversationId: id, created, response }
    },
    onSuccess: ({ conversationId, created, response }) => {
      qc.setQueryData<ChatMessagesResponse>(chatKeys.messages(conversationId), (old) => {
        const conversation = old?.conversation ?? created
        if (!conversation) return old
        const messages = [...(old?.messages ?? []), response.user_message, response.assistant_message]
        return { conversation, messages }
      })
      qc.invalidateQueries({ queryKey: chatKeys.conversations })
      qc.invalidateQueries({ queryKey: chatKeys.status })
    },
  })
}

export function useCancelChatMessage() {
  const qc = useQueryClient()
  return useMutation<{ status: string; cancelling: boolean }, unknown, { conversationId: string; messageId: string }>({
    mutationFn: ({ conversationId, messageId }) => api.chat.cancelMessage(conversationId, messageId),
    onSuccess: (_res, { conversationId }) => {
      qc.invalidateQueries({ queryKey: chatKeys.messages(conversationId) })
      qc.invalidateQueries({ queryKey: chatKeys.status })
    },
  })
}

/** Troca do evento de conversão com a conversa aberta: grava e deixa uma linha de sistema. */
export function useChangeChatEvent() {
  const qc = useQueryClient()
  return useMutation<{ conversation: ChatConversation }, unknown, { conversationId: string; actionType: string | null }>({
    mutationFn: ({ conversationId, actionType }) => api.chat.patchConversation(conversationId, { action_type: actionType }),
    onSuccess: (_res, { conversationId }) => {
      qc.invalidateQueries({ queryKey: chatKeys.messages(conversationId) })
      qc.invalidateQueries({ queryKey: chatKeys.conversations })
    },
  })
}

/**
 * Renomear a conversa na mão. O novo nome aparece na hora (lista e cabeçalho) e,
 * se o servidor recusar, volta ao que era — renomear é barato e o erro é raro.
 */
export function useRenameChatConversation() {
  const qc = useQueryClient()
  return useMutation<{ conversation: ChatConversation }, unknown, { conversationId: string; title: string }>({
    mutationFn: ({ conversationId, title }) => api.chat.patchConversation(conversationId, { title }),
    onMutate: async ({ conversationId, title }) => {
      const lista = qc.getQueryData<{ conversations: ChatConversation[] }>(chatKeys.conversations)
      const mensagens = qc.getQueryData<ChatMessagesResponse>(chatKeys.messages(conversationId))
      if (lista) {
        qc.setQueryData(chatKeys.conversations, {
          conversations: lista.conversations.map((c) => (c.id === conversationId ? { ...c, title } : c)),
        })
      }
      if (mensagens?.conversation) {
        qc.setQueryData(chatKeys.messages(conversationId), { ...mensagens, conversation: { ...mensagens.conversation, title } })
      }
      return { lista, mensagens }
    },
    onError: (_err, { conversationId }, ctx) => {
      const anterior = ctx as { lista?: unknown; mensagens?: unknown } | undefined
      if (anterior?.lista) qc.setQueryData(chatKeys.conversations, anterior.lista)
      if (anterior?.mensagens) qc.setQueryData(chatKeys.messages(conversationId), anterior.mensagens)
    },
  })
}

export interface ChatFeedbackInput {
  conversationId: string
  messageId: string
  rating: 1 | -1 | null
  text: string | null
}

/**
 * 👍/👎 + comentário de uma resposta. Otimista: o polegar marca no clique (esperar a
 * ida ao servidor para acender um ícone parece travado) e volta atrás se falhar.
 */
export function useChatFeedback() {
  const qc = useQueryClient()
  return useMutation<{ message: ChatMessage }, unknown, ChatFeedbackInput, { anterior?: ChatMessagesResponse }>({
    mutationFn: ({ conversationId, messageId, rating, text }) => api.chat.setFeedback(conversationId, messageId, { rating, text }),
    onMutate: async ({ conversationId, messageId, rating, text }) => {
      const key = chatKeys.messages(conversationId)
      await qc.cancelQueries({ queryKey: key })
      const anterior = qc.getQueryData<ChatMessagesResponse>(key)
      if (anterior) {
        qc.setQueryData<ChatMessagesResponse>(key, {
          ...anterior,
          messages: anterior.messages.map((m) => (m.id === messageId ? { ...m, feedback_rating: rating, feedback_text: text } : m)),
        })
      }
      return { anterior }
    },
    onError: (_err, { conversationId }, ctx) => {
      if (ctx?.anterior) qc.setQueryData(chatKeys.messages(conversationId), ctx.anterior)
    },
  })
}

/** A mensagem `pending` (se houver) do histórico carregado. */
export function pendingMessageOf(data: ChatMessagesResponse | undefined): ChatMessage | null {
  if (!data) return null
  return data.messages.find((m) => m.status === 'pending') ?? null
}
