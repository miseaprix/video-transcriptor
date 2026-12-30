import { useEffect } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { aiWebsocketUrl, getAiState } from '../lib/api'
import type { AiChat, AiChatMessage, AiJob, AiState } from '../lib/types'

export function isActive(job: AiJob | undefined | null): boolean {
  return job?.status === 'queued' || job?.status === 'running'
}

type AiEvent =
  | { type: 'ready' | 'changed' | 'ping' | 'deleted' }
  | { type: 'job'; job: AiJob }
  | { type: 'message'; chat_id: string; message: AiChatMessage }
  | ({ type: 'answer'; chat_id: string; message_id: string } & Pick<
      AiChatMessage,
      'content' | 'citations'
    >)

/** AI state of a transcription, kept up to date by a WebSocket while the page is open. */
export function useAiState(id: string) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['ai', id],
    queryFn: () => getAiState(id),
    staleTime: 0,
    // Safety net when the WebSocket is blocked by a proxy.
    refetchInterval: (current) =>
      Object.values(current.state.data?.jobs ?? {}).some(isActive) ? 5000 : false,
  })

  useEffect(() => {
    let disposed = false
    let socket: WebSocket | null = null
    let timer: number | undefined

    const updateChat = (chatId: string, change: (chat: AiChat) => AiChat) =>
      queryClient.setQueryData<AiChat>(['ai-chat', id, chatId], (old) => old && change(old))
    const updateMessage = (chatId: string, messageId: string, changes: Partial<AiChatMessage>) =>
      updateChat(chatId, (chat) => ({
        ...chat,
        messages: chat.messages.map((message) =>
          message.id === messageId ? { ...message, ...changes } : message,
        ),
      }))

    const connect = () => {
      socket = new WebSocket(aiWebsocketUrl(id))
      socket.onmessage = (message) => {
        const event = JSON.parse(message.data as string) as AiEvent
        if (event.type === 'ready' || event.type === 'changed') {
          // Also after a reconnection: whatever was missed is read again.
          void queryClient.invalidateQueries({ queryKey: ['ai', id] })
          if (event.type === 'ready') {
            void queryClient.invalidateQueries({ queryKey: ['ai-chat', id] })
          }
        } else if (event.type === 'answer') {
          const { content, citations } = event
          updateMessage(event.chat_id, event.message_id, { content, citations })
        } else if (event.type === 'message') {
          updateMessage(event.chat_id, event.message.id, event.message)
        } else if (event.type === 'job' && event.job.target_id !== null) {
          const { job } = event
          updateChat(event.job.target_id, (chat) => ({ ...chat, job }))
        } else if (event.type === 'job') {
          queryClient.setQueryData<AiState>(['ai', id], (old) =>
            old ? { ...old, jobs: { ...old.jobs, [event.job.kind]: event.job } } : old,
          )
          if (!isActive(event.job)) {
            void queryClient.invalidateQueries({ queryKey: ['ai', id] })
          }
        }
      }
      socket.onclose = () => {
        if (!disposed) timer = window.setTimeout(connect, 2500)
      }
    }

    connect()
    return () => {
      disposed = true
      window.clearTimeout(timer)
      socket?.close()
    }
  }, [id, queryClient])

  return query
}
