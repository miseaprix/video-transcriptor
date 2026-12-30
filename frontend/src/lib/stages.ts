import type { StageEvent } from './types'

export type StageState = 'done' | 'running' | 'failed' | 'pending'

/**
 * State of a stage from its latest event: after a relaunch, a stage failed earlier shows its new
 * run. A past failure counts only while the transcription is still failed.
 */
export function stageState(events: StageEvent[], stage: string, failed: boolean): StageState {
  const last = events.filter((event) => event.stage === stage && event.status !== 'info').at(-1)
  if (!last) return 'pending'
  if (last.status === 'failed') return failed ? 'failed' : 'pending'
  return last.status as StageState
}

/** Start of the current run: the latest relaunch or restart, the import otherwise. */
export function runStartedAt(events: StageEvent[], createdAt: string): string {
  const restarts = events.filter((event) => event.stage === 'queued' && event.status === 'info')
  return restarts.at(-1)?.at ?? createdAt
}
