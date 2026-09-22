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
      return data && hasPendingMessage(data.messages) ? CHAT_POLL_INTERVAL_MS : false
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

/** A mensagem `pending` (se houver) do histórico carregado. */
export function pendingMessageOf(data: ChatMessagesResponse | undefined): ChatMessage | null {
  if (!data) return null
  return data.messages.find((m) => m.status === 'pending') ?? null
}
