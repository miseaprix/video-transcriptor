import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowLeft,
  AudioWaveform,
  Check,
  CheckCircle2,
  Clock3,
  Database,
  DownloadCloud,
  Info,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react'

import type { StageEvent, TranscriptionSummary } from '../lib/types'
import { formatClock, formatTime } from '../lib/format'
import { runStartedAt, stageState } from '../lib/stages'
import { StatusBadge } from './StatusBadge'
import { Button, buttonClasses } from './Button'
import { useEngineStatus } from '../hooks/useEngineStatus'
import { useRetryTranscription } from '../hooks/useRetryTranscription'
import { cn } from '../lib/utils'

const stageDefinitions = [
  {
    key: 'receiving',
    label: 'Réception de la vidéo',
    youtubeLabel: 'Téléchargement de la vidéo',
    description: 'Le fichier est récupéré et stocké sur cet appareil.',
    icon: DownloadCloud,
  },
  {
    key: 'verifying',
    label: 'Vérification du fichier',
    description: 'FFprobe contrôle la durée, les pistes et prépare la lecture web.',
    icon: ShieldCheck,
  },
  {
    key: 'preparing_audio',
    label: 'Préparation de l’audio',
    description: 'Extraction d’une piste WAV 16 kHz mono avec FFmpeg.',
    icon: AudioWaveform,
  },
  {
    key: 'transcribing',
    label: 'Transcription en cours',
    description: 'Whisper analyse la parole et produit les horodatages.',
    icon: Sparkles,
  },
  {
    key: 'saving',
    label: 'Enregistrement',
    description: 'Texte, segments et sous-titres sont sauvegardés localement.',
    icon: Database,
  },
  {
    key: 'completed',
    label: 'Terminé',
    description: 'La vidéo et sa transcription sont prêtes.',
    icon: CheckCircle2,
  },
] as const

function useElapsed(createdAt: string, active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const interval = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(interval)
  }, [active])
  return Math.max(0, (now - new Date(createdAt).getTime()) / 1000)
}

function lastEventAt(events: StageEvent[], stage: string): string | null {
  const stageEvents = events.filter((event) => event.stage === stage)
  if (!stageEvents.length) return null
  return stageEvents[stageEvents.length - 1]?.at ?? null
}

export function PipelineView({ transcription }: { transcription: TranscriptionSummary }) {
  const { data: engine } = useEngineStatus()
  const active = transcription.status === 'processing' || transcription.status === 'queued'
  const elapsed = useElapsed(runStartedAt(transcription.stage_events, transcription.created_at), active)
  const failed = transcription.status === 'failed'
  const retry = useRetryTranscription(transcription.id)

  const currentIndex = useMemo(() => {
    const index = stageDefinitions.findIndex((stage) => stage.key === transcription.stage)
    return index >= 0 ? index : 0
  }, [transcription.stage])

  const statuses = stageDefinitions.map((stage) => ({
    ...stage,
    state: stageState(transcription.stage_events, stage.key, failed),
    at: lastEventAt(transcription.stage_events, stage.key),
  }))

  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,1.35fr)_minmax(310px,0.65fr)]">
      <section className="surface overflow-hidden">
        <div className="border-b border-line bg-[linear-gradient(110deg,#FBFAFF_0%,#FFFFFF_50%,#F8FAFF_100%)] dark:bg-[linear-gradient(110deg,#17182A_0%,#141522_50%,#131927_100%)] px-5 py-5 sm:px-7 sm:py-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <span
                  className={cn(
                    'relative flex size-2',
                    failed ? 'text-danger' : 'text-brand',
                  )}
                >
                  <span
                    className={cn(
                      'absolute inline-flex size-full rounded-full opacity-50',
                      failed ? 'bg-danger' : 'animate-ping bg-brand',
                    )}
                  />
                  <span
                    className={cn(
                      'relative size-2 rounded-full',
                      failed ? 'bg-danger' : 'bg-brand',
                    )}
                  />
                </span>
                <span className="text-[10px] font-bold uppercase tracking-[0.15em] text-ink-muted">
                  {failed ? 'Traitement interrompu' : 'Pipeline en temps réel'}
                </span>
              </div>
              <h2 className="mt-3 text-[22px] font-extrabold tracking-[-0.04em] text-ink sm:text-[25px]">
                {failed
                  ? 'Le traitement a échoué'
                  : transcription.status === 'queued'
                    ? 'Votre vidéo est en file d’attente'
                    : 'Transcription en cours'}
              </h2>
              <p className="mt-1.5 max-w-xl text-[12.5px] leading-6 text-ink-soft">
                {failed
                  ? 'Le fichier n’a pas pu être transcrit. Le message ci-dessous explique la cause réelle remontée par le pipeline. Relancer reprend à l’étape ratée sans refaire ce qui est déjà prêt.'
                  : statuses[currentIndex]?.description}
              </p>
            </div>
            <div className="flex items-center gap-2">
              <StatusBadge status={transcription.status} />
              {!failed ? (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1 text-[10.5px] font-medium tabular-nums text-ink-muted">
                  <Clock3 className="size-3" />
                  {formatClock(elapsed)}
                </span>
              ) : null}
            </div>
          </div>

          <div className="mt-5 flex gap-1" aria-hidden>
            {statuses.map((stage, index) => (
              <span
                key={stage.key}
                className={cn(
                  'h-1 flex-1 rounded-full transition-colors duration-500',
                  stage.state === 'failed'
                    ? 'bg-danger/70'
                    : stage.state === 'done'
                      ? 'bg-brand'
                      : stage.state === 'running'
                        ? 'bg-gradient-to-r from-brand to-brand-secondary'
                        : 'bg-surface-muted',
                  index === currentIndex && !failed && active ? 'animate-pulse' : '',
                )}
              />
            ))}
          </div>
        </div>

        {failed ? (
          <div className="m-5 rounded-2xl border border-danger-line bg-danger-soft p-4 sm:m-6">
            <div className="flex items-start gap-3">
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-surface text-danger shadow-sm ring-1 ring-danger-line">
                <AlertTriangle className="size-4" />
              </span>
              <div>
                <p className="text-[12.5px] font-bold text-danger">Message d’erreur</p>
                <p className="mt-1 text-[12px] leading-6 text-danger">
                  {transcription.error_message ??
                    'Une erreur inconnue est survenue pendant le traitement.'}
                </p>
              </div>
            </div>
            <div className="mt-4 flex flex-wrap gap-2">
              <Button size="sm" loading={retry.isPending} onClick={() => retry.mutate()}>
                {retry.isPending ? null : <RotateCcw className="size-3.5" />}
                Relancer
              </Button>
              <Link to="/" className={buttonClasses({ variant: 'secondary', size: 'sm' })}>
                <RefreshCw className="size-3.5" />
                Réimporter une vidéo
              </Link>
              <Link
                to="/transcriptions"
                className={buttonClasses({ variant: 'secondary', size: 'sm' })}
              >
                <ArrowLeft className="size-3.5" />
                Retour à la bibliothèque
              </Link>
            </div>
          </div>
        ) : null}

        <ol className="px-5 py-3 sm:px-7 sm:py-4" aria-live="polite">
          {statuses.map((stage, index) => {
            const Icon = stage.icon
            const isLast = index === statuses.length - 1
            const state = stage.state
            return (
              <li key={stage.key} className="relative flex gap-3.5 pb-6 last:pb-2">
                {!isLast ? (
                  <span
                    className={cn(
                      'absolute left-[15px] top-8 h-[calc(100%-28px)] w-px',
                      state === 'done' ? 'bg-brand/35' : 'bg-line',
                    )}
                    aria-hidden
                  />
                ) : null}
                <span
                  className={cn(
                    'relative z-10 grid size-8 shrink-0 place-items-center rounded-full border text-[11px] font-bold transition-all',
                    state === 'done' &&
                      'border-brand bg-brand text-white shadow-[0_6px_14px_-7px_rgba(89,85,232,0.8)]',
                    state === 'running' &&
                      'border-brand/30 bg-brand-soft text-brand-700 ring-4 ring-brand/5',
                    state === 'pending' && 'border-line bg-surface text-ink-faint',
                    state === 'failed' && 'border-danger-line bg-danger-soft text-danger',
                  )}
                >
                  {state === 'done' ? (
                    <Check className="size-3.5" strokeWidth={3} />
                  ) : state === 'running' ? (
                    <LoaderCircle className="size-3.5 animate-spin" />
                  ) : state === 'failed' ? (
                    <X className="size-3.5" strokeWidth={2.6} />
                  ) : (
                    <Icon className="size-3.5" />
                  )}
                </span>
                <div className="flex min-w-0 flex-1 items-start justify-between gap-3 pt-0.5">
                  <div className="min-w-0">
                    <p
                      className={cn(
                        'text-[12.5px] font-semibold transition-colors',
                        state === 'pending' ? 'text-ink-faint' : 'text-ink',
                        state === 'running' && 'text-brand-800',
                      )}
                    >
                      {stage.key === 'receiving' && transcription.source === 'youtube'
                        ? stage.youtubeLabel
                        : stage.label}
                    </p>
                    <p
                      className={cn(
                        'mt-0.5 text-[10.5px] leading-5',
                        state === 'pending' ? 'text-ink-faint/80' : 'text-ink-muted',
                      )}
                    >
                      {state === 'running'
                        ? stage.description
                        : state === 'done'
                          ? 'Terminé'
                          : state === 'failed'
                            ? 'Interrompu'
                            : 'En attente'}
                    </p>
                  </div>
                  <div className="shrink-0 pt-0.5 text-right">
                    {stage.at ? (
                      <span className="inline-flex items-center gap-1 font-mono text-[10px] tabular-nums text-ink-muted">
                        <Clock3 className="size-2.5" />
                        {formatTime(stage.at)}
                      </span>
                    ) : (
                      <span className="text-[9.5px] text-ink-faint">—</span>
                    )}
                  </div>
                </div>
              </li>
            )
          })}
        </ol>
      </section>

      <div className="space-y-4">
        <section className="rounded-2xl border border-line bg-[linear-gradient(120deg,#F5F4FF_0%,#FBFBFF_56%,#F1F6FF_100%)] dark:bg-[linear-gradient(120deg,#1B1A2E_0%,#151624_56%,#141B2A_100%)] p-5">
          <div className="flex items-center gap-2">
            <span className="grid size-8 place-items-center rounded-xl bg-surface text-brand shadow-sm ring-1 ring-line">
              <Info className="size-4" />
            </span>
            <p className="text-[12px] font-bold text-ink">Vous pouvez fermer cette page</p>
          </div>
          <p className="mt-3 text-[11.5px] leading-6 text-ink-soft">
            La progression est enregistrée en backend et sera restaurée à l’ouverture. Le
            premier traitement peut télécharger le modèle Whisper (plusieurs centaines de Mo)
            avant de commencer la transcription.
          </p>
          {engine?.model_status === 'downloading' ? (
            <div className="mt-3 flex items-center gap-2 rounded-xl bg-surface/80 px-3 py-2 ring-1 ring-line">
              <LoaderCircle className="size-3.5 animate-spin text-brand" />
              <span className="text-[10.5px] font-medium text-brand-800">
                Téléchargement du modèle en cours…
              </span>
            </div>
          ) : null}
        </section>

        <section className="surface p-5">
          <p className="text-[10px] font-bold uppercase tracking-[0.13em] text-ink-faint">
            Traitement local
          </p>
          <div className="mt-3 space-y-3">
            {[
              ['Audio', 'WAV 16 kHz mono'],
              ['Transcription', engine?.engine_label ?? transcription.engine ?? 'Whisper'],
              ['Modèle', engine?.model ?? transcription.model ?? 'Détection…'],
              ['Réseau', 'Aucun envoi vers un service cloud'],
            ].map(([label, value]) => (
              <div key={label} className="flex items-start justify-between gap-3">
                <span className="text-[10.5px] text-ink-muted">{label}</span>
                <span className="max-w-[190px] truncate text-right text-[10.5px] font-semibold text-ink-soft" title={value}>
                  {value}
                </span>
              </div>
            ))}
          </div>
          <div className="mt-4 flex items-center gap-1.5 border-t border-line pt-3 text-[10px] text-ink-faint">
            <ShieldCheck className="size-3 text-success" />
            Vos fichiers ne quittent pas cet appareil.
          </div>
        </section>

        <Link
          to="/transcriptions"
          className={buttonClasses({ variant: 'ghost', size: 'sm', className: 'w-full' })}
        >
          <ArrowLeft className="size-3.5" />
          Voir la bibliothèque
        </Link>
      </div>
    </div>
  )
}
