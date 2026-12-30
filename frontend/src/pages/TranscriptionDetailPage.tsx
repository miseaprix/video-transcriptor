import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { toast } from 'sonner'
import {
  AlertCircle,
  ArrowLeft,
  CalendarDays,
  Captions,
  Clock3,
  Download,
  ExternalLink,
  FileVideo2,
  HardDrive,
  Languages,
  LoaderCircle,
  MonitorPlay,
  ShieldCheck,
  Trash2,
  Youtube,
} from 'lucide-react'

import { ApiError, deleteTranscription } from '../lib/api'
import { useConfig } from '../lib/config'
import { useTranscriptionLive } from '../hooks/useTranscriptionLive'
import {
  formatBytes,
  formatDate,
  formatDurationHuman,
  formatResolution,
  languageName,
} from '../lib/format'
import type { TranscriptionDetail } from '../lib/types'
import { HistoryCard } from '../components/HistoryCard'
import { PipelineView } from '../components/PipelineView'
import { TranscriptPanel } from '../components/TranscriptPanel'
import { VideoPlayer } from '../components/VideoPlayer'
import { Waveform } from '../components/Waveform'
import { StatusBadge } from '../components/StatusBadge'
import { Button, buttonClasses } from '../components/Button'
import { Modal } from '../components/Modal'
import { FolderCard } from '../components/Folders'

function DetailsCard({ transcription }: { transcription: TranscriptionDetail }) {
  return (
    <section className="surface p-4 sm:p-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-surface-muted text-brand-700">
            {transcription.source === 'youtube' ? (
              <Youtube className="size-4" />
            ) : (
              <FileVideo2 className="size-4" />
            )}
          </span>
          <div className="min-w-0">
            <p className="text-[9.5px] font-bold uppercase tracking-[0.13em] text-ink-faint">
              Source
            </p>
            <div className="mt-0.5 flex items-center gap-1.5 text-[12px] font-semibold text-ink">
              {transcription.source === 'youtube' ? 'YouTube' : 'Upload local'}
              {transcription.source_url ? (
                <a
                  href={transcription.source_url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-brand-700 hover:text-brand-800"
                  aria-label="Ouvrir la vidéo YouTube d’origine"
                >
                  <ExternalLink className="size-3" />
                </a>
              ) : null}
            </div>
          </div>
        </div>

        {transcription.download_url ? (
          <a
            href={transcription.download_url}
            download
            className={buttonClasses({ variant: 'secondary', size: 'sm', className: 'shrink-0' })}
          >
            <Download className="size-3.5" />
            {transcription.has_video ? 'Télécharger le MP4' : 'Télécharger l’audio'}
          </a>
        ) : null}
      </div>

      <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 border-t border-line pt-4">
        <div>
          <dt className="flex items-center gap-1.5 text-[9.5px] font-medium uppercase tracking-[0.1em] text-ink-faint">
            <Clock3 className="size-3" />
            Durée
          </dt>
          <dd className="mt-1 text-[12px] font-semibold text-ink">
            {formatDurationHuman(transcription.duration_seconds)}
          </dd>
        </div>
        <div>
          <dt className="flex items-center gap-1.5 text-[9.5px] font-medium uppercase tracking-[0.1em] text-ink-faint">
            <HardDrive className="size-3" />
            Poids
          </dt>
          <dd className="mt-1 text-[12px] font-semibold text-ink">
            {formatBytes(transcription.file_size)}
          </dd>
        </div>
        <div>
          <dt className="flex items-center gap-1.5 text-[9.5px] font-medium uppercase tracking-[0.1em] text-ink-faint">
            <MonitorPlay className="size-3" />
            Résolution
          </dt>
          <dd className="mt-1 text-[12px] font-semibold text-ink">
            {formatResolution(transcription.width, transcription.height)}
          </dd>
        </div>
        <div>
          <dt className="flex items-center gap-1.5 text-[9.5px] font-medium uppercase tracking-[0.1em] text-ink-faint">
            <CalendarDays className="size-3" />
            Importée le
          </dt>
          <dd className="mt-1 text-[12px] font-semibold text-ink">
            {formatDate(transcription.created_at)}
          </dd>
        </div>
      </dl>

      <div className="mt-4 flex items-center justify-between gap-3 border-t border-line pt-3">
        <div className="min-w-0">
          <p className="text-[9.5px] font-medium uppercase tracking-[0.1em] text-ink-faint">
            Moteur
          </p>
          <p className="mt-0.5 truncate text-[10.5px] font-medium text-ink-soft">
            {transcription.engine ?? 'Whisper'}
          </p>
        </div>
        <span className="max-w-[200px] truncate font-mono text-[9.5px] text-ink-faint" title={transcription.model ?? ''}>
          {transcription.model ?? ''}
        </span>
      </div>

      {transcription.vocabulary.length > 0 || transcription.vocabulary_ignored.length > 0 ? (
        <div className="mt-3 border-t border-line pt-3">
          <p className="text-[9.5px] font-medium uppercase tracking-[0.1em] text-ink-faint">
            Vocabulaire employé
          </p>
          <p className="mt-0.5 break-words text-[10.5px] font-medium leading-5 text-ink-soft">
            {transcription.vocabulary.join(', ')}
          </p>
          {transcription.vocabulary_ignored.length > 0 ? (
            <p className="mt-1 break-words text-[10.5px] leading-5 text-warning">
              Non transmis, liste trop longue : {transcription.vocabulary_ignored.join(', ')}
            </p>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}

function DetailSkeleton() {
  return (
    <div className="animate-pulse">
      <div className="skeleton h-3 w-32" />
      <div className="mt-5 skeleton h-9 w-2/3 max-w-xl" />
      <div className="mt-4 flex gap-2">
        <div className="skeleton h-6 w-24 rounded-full" />
        <div className="skeleton h-6 w-20 rounded-full" />
        <div className="skeleton h-6 w-28 rounded-full" />
      </div>
      <div className="mt-7 grid gap-5 lg:grid-cols-[0.92fr_1.08fr]">
        <div className="space-y-4">
          <div className="skeleton aspect-video w-full rounded-2xl" />
          <div className="skeleton h-40 w-full rounded-2xl" />
        </div>
        <div className="skeleton h-[620px] w-full rounded-2xl" />
      </div>
    </div>
  )
}

function NotFoundState() {
  return (
    <div className="surface mx-auto mt-16 flex max-w-lg flex-col items-center px-6 py-14 text-center">
      <span className="grid size-14 place-items-center rounded-2xl bg-brand-soft text-brand">
        <FileVideo2 className="size-6" />
      </span>
      <h1 className="mt-5 text-[21px] font-bold text-ink">Transcription introuvable</h1>
      <p className="mt-2 max-w-sm text-[12.5px] leading-6 text-ink-muted">
        Cette transcription n’existe pas ou a été supprimée de cet appareil.
      </p>
      <Link to="/transcriptions" className={buttonClasses({ className: 'mt-6' })}>
        <ArrowLeft className="size-4" />
        Retour à la bibliothèque
      </Link>
    </div>
  )
}

export function TranscriptionDetailPage() {
  const { id } = useParams<{ id: string }>()
  const { config } = useConfig()
  const query = useTranscriptionLive(id)
  const navigate = useNavigate()
  const mediaRef = useRef<HTMLMediaElement | null>(null)
  const [currentTime, setCurrentTime] = useState(0)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [deleting, setDeleting] = useState(false)

  const transcription = query.data

  useEffect(() => {
    setCurrentTime(0)
  }, [id])

  useEffect(() => {
    if (!transcription) return
    document.title = `${transcription.title} — ${config.app_name}`
    return () => {
      document.title = `${config.app_name} — ${config.app_tagline}`
    }
  }, [transcription, config.app_name, config.app_tagline])

  // Where the voice extract being played ends.
  const stopAt = useRef<number | null>(null)

  const handleSeek = useCallback((seconds: number) => {
    const media = mediaRef.current
    stopAt.current = null
    if (!media) return
    media.currentTime = Math.max(0, seconds)
    setCurrentTime(seconds)
  }, [])

  // On a phone the player is above the panel: bring it back when it is out of sight.
  const handleJump = useCallback(
    (seconds: number) => {
      handleSeek(seconds)
      const box = mediaRef.current?.getBoundingClientRect()
      const header = 80
      if (box && box.bottom < header) window.scrollTo({ top: box.top + window.scrollY - header })
    },
    [handleSeek],
  )

  const handlePlayExtract = useCallback(
    (start: number, end: number) => {
      const media = mediaRef.current
      if (!media) return
      if (!media.paused && stopAt.current === end) {
        media.pause()
        return
      }
      handleSeek(start)
      stopAt.current = end
      // Refused by the browser, or interrupted by another click: nothing to say.
      void media.play().catch(() => undefined)
    },
    [handleSeek],
  )

  const handleTimeUpdate = useCallback((seconds: number) => {
    setCurrentTime(seconds)
    if (stopAt.current !== null && seconds >= stopAt.current) {
      stopAt.current = null
      mediaRef.current?.pause()
    }
  }, [])

  const confirmDelete = async () => {
    if (!id) return
    setDeleting(true)
    try {
      await deleteTranscription(id)
      toast.success('Transcription supprimée', {
        description: 'La vidéo et tous ses fichiers ont été retirés de cet appareil.',
      })
      navigate('/transcriptions', { replace: true })
    } catch (error) {
      toast.error('Suppression impossible', {
        description:
          error instanceof ApiError ? error.message : 'Une erreur inattendue est survenue.',
      })
      setDeleting(false)
    }
  }

  if (query.isLoading && !transcription) return <DetailSkeleton />

  if (query.isError && !transcription) {
    if (query.error instanceof ApiError && query.error.status === 404) return <NotFoundState />
    return (
      <div className="surface mx-auto mt-16 flex max-w-lg flex-col items-center px-6 py-14 text-center">
        <span className="grid size-14 place-items-center rounded-2xl bg-danger-soft text-danger">
          <AlertCircle className="size-6" />
        </span>
        <h1 className="mt-5 text-[21px] font-bold text-ink">Impossible de charger la page</h1>
        <p className="mt-2 max-w-sm text-[12.5px] leading-6 text-ink-muted">
          Le serveur n’a pas pu renvoyer cette transcription. Vérifiez que le backend est
          disponible, puis réessayez.
        </p>
        <div className="mt-6 flex gap-2">
          <Button variant="secondary" onClick={() => void query.refetch()}>
            <LoaderCircle className="size-4" />
            Réessayer
          </Button>
          <Link to="/transcriptions" className={buttonClasses()}>
            Bibliothèque
          </Link>
        </div>
      </div>
    )
  }

  if (!transcription) return <NotFoundState />

  const isCompleted = transcription.status === 'completed' 
  const isFailed = transcription.status === 'failed'
  const sourceIcon =
    transcription.source === 'youtube' ? (
      <Youtube className="size-3.5 text-youtube" />
    ) : (
      <FileVideo2 className="size-3.5 text-brand" />
    )

  return (
    <div className="pb-12">
      <div className="animate-fade-up">
        <Link
          to="/transcriptions"
          className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold text-ink-muted transition hover:text-brand-700"
        >
          <ArrowLeft className="size-3.5" />
          Mes transcriptions
        </Link>

        <div className="mt-4 flex flex-col gap-4 xl:flex-row xl:items-start xl:justify-between">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <StatusBadge status={transcription.status} />
              <span className="inline-flex items-center gap-1.5 text-[10.5px] font-medium text-ink-muted">
                {sourceIcon}
                {transcription.source === 'youtube' ? 'YouTube' : 'Upload'}
              </span>
              <span className="size-0.5 rounded-full bg-ink-faint" />
              <span className="text-[10.5px] text-ink-muted">
                {formatDate(transcription.created_at)}
              </span>
              {isCompleted ? (
                <>
                  <span className="size-0.5 rounded-full bg-ink-faint" />
                  <span className="inline-flex items-center gap-1.5 text-[10.5px] text-ink-muted">
                    <Languages className="size-3.5" />
                    {languageName(transcription.language_code)}
                  </span>
                  <span className="size-0.5 rounded-full bg-ink-faint" />
                  <span className="inline-flex items-center gap-1.5 text-[10.5px] text-ink-muted">
                    <Captions className="size-3.5" />
                    {transcription.segments.length} segments
                  </span>
                </>
              ) : null}
            </div>

            <h1 className="mt-3 max-w-4xl text-balance text-[26px] font-extrabold leading-[1.15] tracking-[-0.04em] text-ink sm:text-[32px] xl:text-[36px]">
              {transcription.title}
            </h1>

            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-[11px] text-ink-muted">
              <span className="inline-flex items-center gap-1.5">
                <Clock3 className="size-3.5" />
                {formatDurationHuman(transcription.duration_seconds)}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <HardDrive className="size-3.5" />
                {formatBytes(transcription.file_size)}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <MonitorPlay className="size-3.5" />
                {formatResolution(transcription.width, transcription.height)}
              </span>
              {transcription.source_url ? (
                <a
                  href={transcription.source_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 font-semibold text-brand-700 hover:text-brand-800"
                >
                  Voir la source
                  <ExternalLink className="size-3" />
                </a>
              ) : null}
            </div>
          </div>

          <Button
            variant="secondary"
            onClick={() => setDeleteOpen(true)}
            className="shrink-0 self-start text-danger hover:border-danger-line hover:bg-danger-soft hover:text-danger"
          >
            <Trash2 className="size-4" />
            Supprimer
          </Button>
        </div>
      </div>

      <div className="mt-7">
        {isCompleted ? (
          <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,0.92fr)_minmax(0,1.08fr)]">
            <div className="min-w-0 space-y-3.5 lg:sticky lg:top-6">
              <VideoPlayer
                transcription={transcription}
                mediaRef={mediaRef}
                onTimeUpdate={handleTimeUpdate}
              />
              {transcription.media_url ? (
                <Waveform
                  peaksUrl={`/api/transcriptions/${transcription.id}/peaks`}
                  mediaRef={mediaRef}
                  duration={transcription.duration_seconds}
                  segments={transcription.segments}
                  onSeek={handleSeek}
                />
              ) : null}
              <div className="flex items-start gap-2 px-1 py-0.5">
                <ShieldCheck className="mt-0.5 size-3.5 shrink-0 text-success" />
                <p className="text-[10px] leading-5 text-ink-muted">
                  Transcription locale — générée par{' '}
                  <strong className="font-semibold text-ink-soft">
                    {transcription.engine ?? 'Whisper'}
                  </strong>{' '}
                  {transcription.model ? `(modèle ${transcription.model})` : ''} sur cet appareil.
                  Les horodatages proviennent directement du modèle, sans estimation.
                </p>
              </div>
              <DetailsCard transcription={transcription} />
              <FolderCard transcriptionId={transcription.id} />
            </div>

            <TranscriptPanel
              transcription={transcription}
              currentTime={currentTime}
              onSeek={handleSeek}
              onJump={handleJump}
              onPlayExtract={handlePlayExtract}
            />
          </div>
        ) : (
          <PipelineView transcription={transcription} />
        )}
      </div>

      <HistoryCard transcription={transcription} />

      {isFailed ? (
        <p className="mt-4 flex items-center gap-1.5 text-[10.5px] text-ink-muted">
          <ShieldCheck className="size-3 text-success" />
          Aucun fichier n’a été transmis à un service externe.
        </p>
      ) : null}

      <Modal
        open={deleteOpen}
        onClose={() => {
          if (!deleting) setDeleteOpen(false)
        }}
        title="Supprimer cette transcription ?"
        description="La vidéo, l’audio, la miniature, les sous-titres et toute la transcription seront supprimés définitivement de cet appareil."
        tone="danger"
        footer={
          <>
            <Button variant="secondary" onClick={() => setDeleteOpen(false)} disabled={deleting}>
              Annuler
            </Button>
            <Button variant="danger" onClick={() => void confirmDelete()} loading={deleting}>
              <Trash2 className="size-4" />
              Supprimer définitivement
            </Button>
          </>
        }
      >
        <div className="flex items-center gap-3 rounded-xl border border-line bg-surface-soft p-3">
          <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-surface text-danger ring-1 ring-line">
            <Trash2 className="size-4" />
          </span>
          <p className="min-w-0 flex-1 truncate text-[12.5px] font-semibold text-ink">
            {transcription.title}
          </p>
        </div>
      </Modal>
    </div>
  )
}
