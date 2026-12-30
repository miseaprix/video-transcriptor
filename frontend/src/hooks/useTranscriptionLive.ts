import { useEffect } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { getTranscription, websocketUrl } from '../lib/api'
import type { TranscriptionDetail, TranscriptionSummary } from '../lib/types'

interface ProgressMessage {
  type: 'progress' | 'completed' | 'deleted' | 'ping'
  transcription?: TranscriptionSummary
  transcription_id?: string
  id?: string
}

export function useTranscriptionLive(id: string | undefined) {
  const queryClient = useQueryClient()

  const query = useQuery({
    queryKey: ['transcription', id],
    queryFn: () => getTranscription(id!),
    enabled: Boolean(id),
    staleTime: 0,
    retry: 1,
    refetchInterval: (current) => {
      const data = current.state.data as TranscriptionDetail | undefined
      return data && (data.status === 'processing' || data.status === 'queued') ? 2500 : false
    },
  })

  const status = query.data?.status
  const active = status === 'queued' || status === 'processing'

  useEffect(() => {
    if (!id || !active) return
    let disposed = false
    let socket: WebSocket | null = null
    let retryTimer: number | undefined
    let completionFetchStarted = false

    const refreshDetail = () => {
      if (disposed || completionFetchStarted) return
      completionFetchStarted = true
      void getTranscription(id)
        .then((detail) => {
          if (!disposed) {
            queryClient.setQueryData(['transcription', id], detail)
          }
        })
        .catch(() => {
          completionFetchStarted = false
          void queryClient.invalidateQueries({ queryKey: ['transcription', id] })
        })
    }

    const connect = () => {
      if (disposed) return
      socket = new WebSocket(websocketUrl(id))

      socket.onmessage = (event) => {
        let message: ProgressMessage
        try {
          message = JSON.parse(event.data) as ProgressMessage
        } catch {
          return
        }
        if (message.type === 'progress' && message.transcription) {
          if (message.transcription.status === 'completed') {
            // A progress summary has no segments. Keep the processing UI until
            // the complete detail has been fetched explicitly.
            refreshDetail()
            return
          }
          queryClient.setQueryData<TranscriptionDetail>(['transcription', id], (old) =>
            old ? { ...old, ...message.transcription } : old,
          )
          return
        }
        if (message.type === 'completed') {
          refreshDetail()
          return
        }
        if (message.type === 'deleted') {
          void queryClient.invalidateQueries({ queryKey: ['transcriptions'] })
        }
      }

      socket.onclose = () => {
        if (disposed) return
        retryTimer = window.setTimeout(connect, 2500)
      }
    }

    connect()
    return () => {
      disposed = true
      if (retryTimer) window.clearTimeout(retryTimer)
      socket?.close()
    }
  }, [id, active, queryClient])

  return query
}
