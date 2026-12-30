import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { AlertCircle, Archive, BookOpen, CheckCircle2, Clock3, FolderOpen, RefreshCw } from 'lucide-react'

import { ApiError, getKnowledge, listFolders, moveTranscription, sendKnowledge } from '../lib/api'
import { formatDateTime } from '../lib/format'
import type { AiSource, KnowledgeState } from '../lib/types'
import { cn } from '../lib/utils'
import { Button } from './Button'

export const selectClasses =
  'h-10 w-full rounded-xl border border-line bg-surface-soft px-3 text-[13px] text-ink outline-none transition focus:border-brand/50 focus:bg-surface focus:ring-4 focus:ring-brand/10 disabled:opacity-60'

export function useFolders() {
  return useQuery({ queryKey: ['folders'], queryFn: listFolders })
}

/** Native select of the folders; the empty value is "no folder". */
export function FolderSelect({
  value,
  onChange,
  disabled,
  id,
  emptyLabel = 'Sans dossier',
  className,
}: {
  value: string | null
  onChange: (value: string | null) => void
  disabled?: boolean
  id?: string
  emptyLabel?: string
  className?: string
}) {
  const folders = useFolders()
  return (
    <select
      id={id}
      value={value ?? ''}
      onChange={(event) => onChange(event.target.value || null)}
      disabled={disabled || folders.isLoading}
      className={cn(selectClasses, className)}
    >
      <option value="">{emptyLabel}</option>
      {(folders.data ?? []).map((folder) => (
        <option key={folder.id} value={folder.id}>
          {folder.name}
          {folder.linked ? ' · Open WebUI' : ''}
          {folder.skul.enabled ? ' · Skul' : ''}
        </option>
      ))}
    </select>
  )
}

export function KnowledgeBadge({ state }: { state: KnowledgeState }) {
  if (state.status === 'archived') {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-surface-muted px-2.5 py-1 text-[11.5px] font-semibold text-ink-muted">
        <Archive className="size-3.5" />
        Archivée
      </span>
    )
  }
  if (state.status === 'sent') {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-success-soft px-2.5 py-1 text-[11.5px] font-semibold text-success">
        <CheckCircle2 className="size-3.5" />
        Envoyée{state.sent_at ? ` le ${formatDateTime(state.sent_at)}` : ''}
      </span>
    )
  }
  if (state.status === 'pending') {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-warning-soft px-2.5 py-1 text-[11.5px] font-semibold text-warning">
        <Clock3 className="size-3.5" />
        En attente
        {state.attempts > 0 && state.next_attempt_at
          ? ` · nouvel essai à ${new Date(state.next_attempt_at).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}`
          : ''}
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full bg-danger-soft px-2.5 py-1 text-[11.5px] font-semibold text-danger">
      <AlertCircle className="size-3.5" />
      En échec
    </span>
  )
}

/** Folder of a transcription, its copy in the Open WebUI base and its note in Skul. */
export function FolderCard({ transcriptionId }: { transcriptionId: string }) {
  const queryClient = useQueryClient()
  const folders = useFolders()
  const query = useQuery({
    queryKey: ['knowledge', transcriptionId],
    queryFn: () => getKnowledge(transcriptionId),
    refetchInterval: (current) =>
      [current.state.data?.knowledge?.status, current.state.data?.skul?.status].includes('pending')
        ? 3000
        : false,
  })
  const folder = folders.data?.find((item) => item.id === query.data?.folder_id)
  const states = [
    { label: 'Open WebUI', state: query.data?.knowledge },
    { label: 'Skul', state: query.data?.skul },
  ].filter((item): item is { label: string; state: KnowledgeState } => Boolean(item.state))

  const run = async (action: () => Promise<unknown>, failure: string) => {
    try {
      const result = await action()
      queryClient.setQueryData(['knowledge', transcriptionId], result)
      await queryClient.invalidateQueries({ queryKey: ['folders'] })
      await queryClient.invalidateQueries({ queryKey: ['transcriptions'] })
    } catch (error) {
      toast.error(failure, {
        description: error instanceof ApiError ? error.message : 'Une erreur inattendue est survenue.',
      })
    }
  }

  return (
    <section className="surface p-4 sm:p-5" aria-labelledby="folder-card-title">
      <div className="flex items-center gap-2.5">
        <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-surface-muted text-brand-700">
          <FolderOpen className="size-4" />
        </span>
        <div className="min-w-0">
          <h2 id="folder-card-title" className="text-[13px] font-bold text-ink">
            Dossier
          </h2>
          <p className="text-[11px] text-ink-muted">
            {folder?.linked
              ? `Copiée dans la base « ${folder.knowledge_name ?? folder.knowledge_id} » d’Open WebUI`
              : folder?.skul.enabled
                ? 'Compte-rendu versé dans Skul'
                : 'Les dossiers reliés à Open WebUI nourrissent le chat de leurs réunions'}
          </p>
        </div>
      </div>
      <label className="sr-only" htmlFor="transcription-folder">
        Dossier de cette transcription
      </label>
      <FolderSelect
        id="transcription-folder"
        className="mt-3"
        value={query.data?.folder_id ?? null}
        disabled={query.isLoading}
        onChange={(value) =>
          void run(() => moveTranscription(transcriptionId, value), 'Changement de dossier impossible')
        }
      />
      {states.length ? (
        <div className="mt-3 flex flex-wrap items-start justify-between gap-2">
          <div className="space-y-1.5">
            {states.map(({ label, state }) => (
              <div key={label}>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[11.5px] font-semibold text-ink-soft">{label}</span>
                  <KnowledgeBadge state={state} />
                </div>
                {state.error_message ? (
                  <p
                    role={state.status === 'failed' ? 'alert' : undefined}
                    className="mt-1 text-[12px] leading-5 text-ink-muted"
                  >
                    {state.error_message}
                  </p>
                ) : null}
              </div>
            ))}
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void run(() => sendKnowledge(transcriptionId), 'Envoi impossible')}
          >
            <RefreshCw className="size-3.5" />
            Renvoyer
          </Button>
        </div>
      ) : null}
    </section>
  )
}

/** Documents of the folder which Open WebUI used for an answer. */
export function ChatSources({ sources }: { sources: AiSource[] }) {
  if (sources.length === 0) return null
  return (
    <details className="mt-3 rounded-xl border border-line bg-surface-soft" open>
      <summary className="cursor-pointer px-3.5 py-2.5 text-[12px] font-semibold text-ink-soft">
        <BookOpen className="mr-1.5 inline size-3.5 align-[-2px]" />
        {sources.length > 1 ? `${sources.length} réunions du dossier consultées` : 'Réunion du dossier consultée'}
      </summary>
      <ul className="space-y-2 border-t border-line px-3.5 py-3">
        {sources.map((source, index) => (
          <li key={`${source.transcription_id ?? source.title}-${index}`} className="text-[12.5px] leading-5 text-ink-soft">
            {source.transcription_id ? (
              <Link
                to={`/transcriptions/${encodeURIComponent(source.transcription_id)}`}
                className="font-semibold text-brand-700 hover:text-brand-800"
              >
                {source.title}
              </Link>
            ) : (
              <span className="font-semibold text-ink">{source.title}</span>
            )}
            {source.excerpt ? <span className="block text-ink-muted">« {source.excerpt} »</span> : null}
          </li>
        ))}
      </ul>
    </details>
  )
}
