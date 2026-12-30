import { AlertCircle, RefreshCw } from 'lucide-react'

import { useAiState } from '../../hooks/useAiState'
import type { AiMode } from '../../lib/types'
import { Button } from '../Button'
import { ActionsPanel } from './ActionsPanel'
import { ChatPanel } from './ChatPanel'
import { EmptyState, errorText } from './shared'
import { SummaryPanel } from './SummaryPanel'

export function AiPanel({
  mode,
  transcriptionId,
  title,
  currentTime,
  onJump,
}: {
  mode: AiMode
  transcriptionId: string
  title: string
  currentTime: number
  onJump: (seconds: number) => void
}) {
  const state = useAiState(transcriptionId)

  if (state.isPending) {
    return (
      <div className="space-y-3 p-5" aria-label="Chargement">
        <div className="skeleton h-5 w-40" />
        <div className="skeleton h-20 w-full" />
        <div className="skeleton h-32 w-full" />
      </div>
    )
  }
  if (!state.data) {
    return (
      <EmptyState
        icon={AlertCircle}
        title="Chargement impossible"
        action={
          <Button variant="secondary" onClick={() => void state.refetch()}>
            <RefreshCw className="size-4" />
            Réessayer
          </Button>
        }
      >
        {errorText(state.error)}
      </EmptyState>
    )
  }
  if (mode === 'summary') {
    return (
      <SummaryPanel
        transcriptionId={transcriptionId}
        title={title}
        state={state.data}
        onJump={onJump}
      />
    )
  }
  if (mode === 'actions') {
    return (
      <ActionsPanel
        transcriptionId={transcriptionId}
        title={title}
        state={state.data}
        currentTime={currentTime}
        onJump={onJump}
      />
    )
  }
  return <ChatPanel transcriptionId={transcriptionId} state={state.data} onJump={onJump} />
}
