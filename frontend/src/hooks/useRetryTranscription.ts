import { useMutation, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'

import { ApiError, retryTranscription } from '../lib/api'
import type { TranscriptionDetail } from '../lib/types'

/** Queue a failed transcription again; the page follows it live like a new one. */
export function useRetryTranscription(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => retryTranscription(id),
    onSuccess: (summary) => {
      queryClient.setQueryData<TranscriptionDetail>(['transcription', id], (old) =>
        old ? { ...old, ...summary } : old,
      )
      void queryClient.invalidateQueries({ queryKey: ['transcriptions'] })
    },
    onError: (error) => {
      toast.error('Relance impossible', {
        description:
          error instanceof ApiError ? error.message : 'Une erreur inattendue est survenue.',
      })
      void queryClient.invalidateQueries({ queryKey: ['transcription', id] })
    },
  })
}
