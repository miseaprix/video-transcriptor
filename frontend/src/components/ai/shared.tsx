import { useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useMutation } from '@tanstack/react-query'
import {
  AlertCircle,
  Ban,
  Info,
  Play,
  Settings2,
  ShieldAlert,
  Sparkles,
  Square,
  type LucideIcon,
} from 'lucide-react'
import { toast } from 'sonner'

import { ApiError, cancelAiJob } from '../../lib/api'
import { useConfig } from '../../lib/config'
import { formatDateTime, formatTimestamp } from '../../lib/format'
import type { AiJob } from '../../lib/types'
import { Button, buttonClasses } from '../Button'

export const fieldClasses =
  'mt-1.5 w-full rounded-xl border border-line bg-surface-soft px-3.5 py-2.5 text-[14px] text-ink outline-none transition placeholder:text-ink-faint focus:border-brand/50 focus:bg-surface focus:ring-4 focus:ring-brand/10'

export function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Une erreur inattendue est survenue.'
}

export function showError(title: string) {
  return (error: unknown) => toast.error(title, { description: errorText(error) })
}

export function TimeButton({
  start,
  onJump,
  label,
}: {
  start: number
  onJump: (seconds: number) => void
  label?: string
}) {
  const time = formatTimestamp(start)
  return (
    <button
      type="button"
      onClick={() => onJump(start)}
      aria-label={`Aller à ${time}${label ? ` : ${label}` : ''}`}
      className="inline-flex shrink-0 items-center gap-1 rounded-md bg-brand-soft px-1.5 py-0.5 align-baseline font-mono text-[11px] font-semibold tabular-nums text-brand-700 transition hover:bg-brand hover:text-white"
    >
      <Play className="size-2.5 fill-current" aria-hidden />
      {time}
    </button>
  )
}

/** Reminder shown next to every button which sends the text to an outside service. */
export function ExternalNotice() {
  const { config } = useConfig()
  if (config.ai.locality !== 'external' && config.ai.locality !== 'unknown') return null
  return (
    <p className="mx-auto mt-4 flex max-w-md items-start gap-2 text-left text-[12px] leading-5 text-warning">
      <ShieldAlert className="mt-0.5 size-4 shrink-0" />
      Le texte de la transcription sera envoyé hors de votre réseau, à{' '}
      {config.ai.outside_hosts.join(', ')}.
    </p>
  )
}

export function EmptyState({
  icon: Icon,
  title,
  children,
  action,
}: {
  icon: LucideIcon
  title: string
  children: ReactNode
  action: ReactNode
}) {
  return (
    <div className="flex min-h-[380px] flex-col items-center justify-center px-6 py-12 text-center">
      <span className="grid size-14 place-items-center rounded-2xl bg-brand-soft text-brand">
        <Icon className="size-6" strokeWidth={1.8} />
      </span>
      <h3 className="mt-5 text-[19px] font-extrabold tracking-[-0.03em] text-ink">{title}</h3>
      <div className="mt-2 max-w-md text-[13px] leading-6 text-ink-muted">{children}</div>
      <div className="mt-6">{action}</div>
    </div>
  )
}

/** Nothing is generated again alone: the user decides. */
export function OutdatedNotice({ subject }: { subject: string }) {
  return (
    <p
      role="status"
      className="mx-4 mt-4 flex items-start gap-2 text-[12.5px] leading-5 text-ink-muted sm:mx-5"
    >
      <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
      {subject} d’avant vos derniers changements de noms ou de voix. « Régénérer » en tient compte.
    </p>
  )
}

export function NotConfigured() {
  return (
    <EmptyState
      icon={Settings2}
      title="Choisissez d’abord un modèle"
      action={
        <Link to="/reglages-ia" className={buttonClasses()}>
          <Settings2 className="size-4" />
          Ouvrir les réglages IA
        </Link>
      }
    >
      Indiquez l’adresse de votre serveur Ollama ou d’un service compatible OpenAI. Rien n’est
      envoyé avant ce réglage.
    </EmptyState>
  )
}

export function phaseLabel(job: AiJob): string {
  if (job.status === 'queued') return 'En attente : une autre génération est en cours'
  switch (job.phase) {
    case 'reading':
      return job.total > 1
        ? `Lecture de la transcription, partie ${job.step + 1} sur ${job.total}`
        : 'Lecture de la transcription'
    case 'merging':
      return 'Réunion des parties'
    case 'answering':
      return 'Rédaction de la réponse'
    default:
      return 'Préparation du modèle'
  }
}

function useElapsed(since: string): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  return Math.max(0, Math.round((now - new Date(since).getTime()) / 1000))
}

export function JobProgress({
  transcriptionId,
  job,
}: {
  transcriptionId: string
  job: AiJob
}) {
  const elapsed = useElapsed(job.created_at)
  const cancel = useMutation({
    mutationFn: () => cancelAiJob(transcriptionId, job.id),
    onError: showError('Annulation impossible'),
  })
  const ratio = job.total > 1 ? Math.max(0.04, job.step / job.total) : null
  return (
    <div className="m-4 rounded-2xl border border-line bg-surface-soft p-4 sm:m-5" role="status">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[13px] font-semibold text-ink">{phaseLabel(job)}</p>
          <p className="mt-0.5 break-words text-[11.5px] text-ink-muted">
            <span aria-live="off">{elapsed} s</span> · {job.model}
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          loading={cancel.isPending}
          onClick={() => cancel.mutate()}
        >
          <Square className="size-3 fill-current" />
          Annuler
        </Button>
      </div>
      <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-surface-muted">
        <div
          className={
            ratio === null
              ? 'h-full w-full animate-pulse rounded-full bg-brand/50'
              : 'h-full rounded-full bg-brand transition-[width]'
          }
          style={ratio === null ? undefined : { width: `${ratio * 100}%` }}
        />
      </div>
      {elapsed > 20 && job.step === 0 ? (
        <p className="mt-2.5 text-[11.5px] leading-5 text-ink-muted">
          Le premier chargement du modèle peut prendre plusieurs minutes. Vous pouvez quitter cette
          page : la génération continue.
        </p>
      ) : null}
    </div>
  )
}

export function JobFailure({ job, children }: { job: AiJob; children?: ReactNode }) {
  const cancelled = job.status === 'cancelled'
  const Icon = cancelled ? Ban : AlertCircle
  return (
    <div
      role={cancelled ? 'status' : 'alert'}
      className={
        cancelled
          ? 'm-4 flex gap-2.5 rounded-xl border border-line bg-surface-soft p-3 text-[12.5px] leading-5 text-ink-soft sm:m-5'
          : 'm-4 flex gap-2.5 rounded-xl border border-danger-line bg-danger-soft p-3 text-[12.5px] leading-5 text-danger sm:m-5'
      }
    >
      <Icon className="mt-0.5 size-4 shrink-0" />
      <div>
        {cancelled ? 'Génération annulée.' : job.error_message} {children}
      </div>
    </div>
  )
}

export function ResultFooter({
  model,
  generatedAt,
  parts,
}: {
  model: string
  generatedAt: string
  parts: number
}) {
  return (
    <p className="border-t border-line bg-surface-soft px-4 py-3 text-[11.5px] leading-5 text-ink-muted sm:px-5">
      <Sparkles className="mr-1.5 inline size-3.5 text-brand" aria-hidden />
      Généré par <span className="break-all font-mono text-[11px]">{model}</span> le{' '}
      {formatDateTime(generatedAt)}
      {parts > 1 ? `, après lecture de toute la transcription en ${parts} parties` : ''}. Un modèle
      peut se tromper : vérifiez avec les horodatages.
    </p>
  )
}
