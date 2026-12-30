import { useQuery } from '@tanstack/react-query'
import { ChevronRight, History } from 'lucide-react'

import { getHistory } from '../lib/api'
import {
  FILES,
  TRIGGERS,
  encoderLabel,
  entrySummary,
  seconds,
  shortDate,
  stageLabel,
} from '../lib/history'
import type { HistoryEntry, TranscriptionSummary } from '../lib/types'
import { cn } from '../lib/utils'

const tone: Record<string, string> = {
  completed: 'bg-success',
  failed: 'bg-danger',
  running: 'bg-brand animate-pulse',
}

const stageTone: Record<string, string> = {
  done: 'text-success',
  failed: 'text-danger',
  running: 'text-brand-700',
}

const stageWord: Record<string, string> = {
  done: 'terminée',
  failed: 'en échec',
  running: 'en cours',
  interrupted: 'interrompue',
  cancelled: 'annulée',
}

function Entry({ entry, youtube }: { entry: HistoryEntry; youtube: boolean }) {
  const files = Object.entries(entry.files)
    .map(([name, how]) => FILES[name]?.[how])
    .filter(Boolean)
  const encoder = encoderLabel(entry)
  const facts = [
    ['Déclenchement', entry.trigger ? (TRIGGERS[entry.trigger] ?? entry.trigger) : null],
    ['Durée', seconds(entry.seconds)],
    [entry.kind === 'summary' ? 'Modèle' : 'Moteur', [entry.engine, entry.model].filter(Boolean).join(' · ')],
    ['Encodeur vidéo', encoder],
    ['Fichiers', files.join(', ')],
    ['Code d’erreur', entry.error_code],
  ].filter(([, value]) => value)

  return (
    <li>
      <details className="group/entry">
        <summary className="flex cursor-pointer list-none items-start gap-2.5 rounded-lg px-2 py-2 hover:bg-surface-soft [&::-webkit-details-marker]:hidden">
          <span className={cn('mt-[5px] size-2 shrink-0 rounded-full', tone[entry.status] ?? 'bg-warning')} />
          <span className="min-w-0 flex-1 text-[11.5px] leading-5 text-ink-soft">
            {entrySummary(entry, youtube)}
          </span>
          <ChevronRight className="mt-0.5 size-3.5 shrink-0 text-ink-faint transition group-open/entry:rotate-90" />
        </summary>
        <div className="mb-2 ml-[18px] mt-1 space-y-3 border-l border-line pl-3">
          {entry.stages.length ? (
            <ol className="space-y-1">
              {entry.stages.map((stage, index) => (
                <li key={index} className="text-[11px] leading-5">
                  <span className="font-semibold text-ink">{stageLabel(stage.stage, youtube)}</span>
                  <span className={cn('ml-1.5', stageTone[stage.status] ?? 'text-warning')}>
                    {stageWord[stage.status] ?? stage.status}
                  </span>
                  {stage.seconds != null ? (
                    <span className="ml-1.5 tabular-nums text-ink-muted">{seconds(stage.seconds)}</span>
                  ) : null}
                  {stage.started_at ? (
                    <span className="ml-1.5 text-ink-faint">{shortDate(stage.started_at)}</span>
                  ) : null}
                  {stage.message && stage.status !== 'failed' ? (
                    <span className="ml-1.5 text-ink-faint">{stage.message}</span>
                  ) : null}
                </li>
              ))}
            </ol>
          ) : null}
          {facts.length ? (
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-[10.5px] leading-5">
              {facts.map(([label, value]) => (
                <div key={label} className="contents">
                  <dt className="text-ink-faint">{label}</dt>
                  <dd className="min-w-0 break-words text-ink-soft">{value}</dd>
                </div>
              ))}
            </dl>
          ) : null}
          {entry.reconstructed ? (
            <p className="text-[10px] italic text-ink-faint">
              Reconstituée à partir du suivi des étapes : fichiers réutilisés et encodeur non enregistrés.
            </p>
          ) : null}
        </div>
      </details>
    </li>
  )
}

export function HistoryCard({ transcription }: { transcription: TranscriptionSummary }) {
  const { id, status, stage } = transcription
  const query = useQuery({
    queryKey: ['history', id, status, stage],
    queryFn: () => getHistory(id),
    placeholderData: (previous) => previous,
  })
  const entries = query.data ?? []
  if (!entries.length) return null

  return (
    <details className="surface group mt-5 p-4 sm:p-5" onToggle={(event) => event.currentTarget.open && void query.refetch()}>
      <summary className="flex cursor-pointer list-none items-center gap-2 [&::-webkit-details-marker]:hidden">
        <History className="size-4 text-brand-700" />
        <span className="text-[12.5px] font-bold text-ink">Historique</span>
        <span className="text-[11px] text-ink-muted">
          {entries.length} {entries.length > 1 ? 'entrées' : 'entrée'}
        </span>
        <ChevronRight className="ml-auto size-4 text-ink-faint transition group-open:rotate-90" />
      </summary>
      <ul className="mt-3 space-y-0.5 border-t border-line pt-2">
        {entries.map((entry) => (
          <Entry key={entry.id} entry={entry} youtube={transcription.source === 'youtube'} />
        ))}
      </ul>
    </details>
  )
}
