import { useRef, useState, type DragEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import {
  AlertCircle,
  ArrowRight,
  AudioLines,
  CheckCircle2,
  Clock3,
  FileVideo2,
  Link2,
  LoaderCircle,
  LockKeyhole,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  X,
  Youtube,
} from 'lucide-react'

import { ApiError, importYoutube, listTranscriptions, uploadVideo } from '../lib/api'
import { useConfig } from '../lib/config'
import {
  formatBytes,
  formatClock,
  formatDate,
  formatDurationHuman,
  sourceLabel,
} from '../lib/format'
import type { TranscriptionStatus } from '../lib/types'
import { Button, buttonClasses } from '../components/Button'
import { StatusBadge } from '../components/StatusBadge'
import { Modal } from '../components/Modal'
import { VocabularyCard } from '../components/VocabularyCard'
import { FolderSelect } from '../components/Folders'
import { cn } from '../lib/utils'

const ACCEPTED = ['.mp4', '.mkv', '.webm', '.mov', '.avi']

interface DuplicateInfo {
  id: string
  title: string
  status: TranscriptionStatus
}

export function NewTranscriptionPage() {
  const { config } = useConfig()
  const navigate = useNavigate()
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [dragging, setDragging] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState(0)
  const [youtubeUrl, setYoutubeUrl] = useState('')
  const [youtubeLoading, setYoutubeLoading] = useState(false)
  const [extraVocabulary, setExtraVocabulary] = useState('')
  const [folderId, setFolderId] = useState<string | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [duplicate, setDuplicate] = useState<DuplicateInfo | null>(null)

  const recent = useQuery({
    queryKey: ['transcriptions', 'recent-home'],
    queryFn: () => listTranscriptions({ limit: 3, sort: 'recent' }),
  })

  const validateAndSetFile = (candidate: File | undefined) => {
    setFormError(null)
    if (!candidate) return
    const extension = `.${candidate.name.split('.').pop()?.toLowerCase() ?? ''}`
    if (!ACCEPTED.includes(extension)) {
      setFormError(
        `Format non pris en charge. Utilisez ${config.accepted_formats.join(', ')}.`,
      )
      return
    }
    if (candidate.size > config.limits.max_file_size_bytes) {
      setFormError(
        `Ce fichier dépasse la limite de ${config.limits.max_file_size_mb} Mo.`,
      )
      return
    }
    setFile(candidate)
  }

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    setDragging(false)
    validateAndSetFile(event.dataTransfer.files?.[0])
  }

  const handleDuplicate = (error: ApiError) => {
    const existingId = error.details.existing_id
    if (typeof existingId === 'string') {
      setDuplicate({
        id: existingId,
        title:
          typeof error.details.existing_title === 'string'
            ? error.details.existing_title
            : 'Transcription existante',
        status:
          (error.details.existing_status as TranscriptionStatus | undefined) ?? 'processing',
      })
    } else {
      setFormError(error.message)
    }
  }

  const startUpload = async () => {
    if (!file || uploading) return
    setUploading(true)
    setUploadProgress(0)
    setFormError(null)
    try {
      const result = await uploadVideo(file, extraVocabulary, folderId, setUploadProgress)
      navigate(`/transcriptions/${result.id}`)
    } catch (error) {
      if (error instanceof ApiError && error.code === 'duplicate') {
        handleDuplicate(error)
      } else if (error instanceof ApiError) {
        setFormError(error.message)
      } else {
        setFormError('L’envoi de la vidéo a échoué. Réessayez.')
      }
      setUploading(false)
    }
  }

  const startYoutube = async () => {
    if (youtubeLoading) return
    setFormError(null)
    const value = youtubeUrl.trim()
    if (!value) {
      setFormError('Collez un lien YouTube pour lancer la transcription.')
      return
    }
    try {
      const parsed = new URL(value)
      const host = parsed.hostname.replace(/^www\./, '')
      if (!(host === 'youtube.com' || host.endsWith('.youtube.com') || host === 'youtu.be')) {
        setFormError('Seules les URL youtube.com et youtu.be sont acceptées.')
        return
      }
    } catch {
      setFormError('Ce lien YouTube n’est pas valide.')
      return
    }

    setYoutubeLoading(true)
    try {
      const result = await importYoutube(value, extraVocabulary, folderId)
      navigate(`/transcriptions/${result.id}`)
    } catch (error) {
      if (error instanceof ApiError && error.code === 'duplicate') {
        handleDuplicate(error)
      } else if (error instanceof ApiError) {
        setFormError(error.message)
      } else {
        setFormError('L’import YouTube a échoué. Réessayez.')
      }
      setYoutubeLoading(false)
    }
  }

  return (
    <div className="pb-8">
      <section className="animate-fade-up">
        <div className="eyebrow">
          <span className="relative flex size-1.5">
            <span className="absolute inline-flex size-full animate-ping rounded-full bg-brand opacity-50" />
            <span className="relative size-1.5 rounded-full bg-brand" />
          </span>
          Transcription locale
        </div>
        <h1 className="mt-5 max-w-[840px] text-balance font-display text-[35px] font-extrabold leading-[1.06] tracking-[-0.045em] text-ink sm:text-[47px] xl:text-[54px]">
          Transformez vos réunions en{' '}
          <span className="gradient-text">contenu exploitable.</span>
        </h1>
        <p className="mt-4 max-w-[650px] text-pretty text-[15px] leading-7 text-ink-soft sm:text-[17px]">
          Uploadez une vidéo ou collez un lien YouTube pour transcrire automatiquement, avec
          des horodatages générés par le modèle — sans aucun envoi vers le cloud.
        </p>

        <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2 text-[12px] font-medium text-ink-muted">
          <span className="inline-flex items-center gap-1.5">
            <CheckCircle2 className="size-3.5 text-success" />
            Transcription horodatée
          </span>
          <span className="inline-flex items-center gap-1.5">
            <CheckCircle2 className="size-3.5 text-success" />
            Export TXT &amp; SRT
          </span>
          <span className="inline-flex items-center gap-1.5">
            <CheckCircle2 className="size-3.5 text-success" />
            Lecture synchronisée
          </span>
        </div>
      </section>

      {formError ? (
        <div
          role="alert"
          className="mt-7 flex items-start gap-3 rounded-2xl border border-danger-line bg-danger-soft px-4 py-3.5 text-sm text-danger animate-fade-in"
        >
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          <div className="flex-1 leading-6">{formError}</div>
          <button
            type="button"
            onClick={() => setFormError(null)}
            className="grid size-6 place-items-center rounded-md hover:bg-danger-soft"
            aria-label="Fermer le message"
          >
            <X className="size-3.5" />
          </button>
        </div>
      ) : null}

      <div className="mt-7 grid items-stretch gap-5 lg:grid-cols-[1.32fr_1fr] xl:gap-6">
        {/* Upload */}
        <section className="surface relative flex flex-col overflow-hidden p-5 sm:p-6">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-2.5">
              <span className="grid size-9 place-items-center rounded-xl bg-brand-soft text-brand-700">
                <UploadCloud className="size-[18px]" />
              </span>
              <div>
                <h2 className="text-[15px] font-bold text-ink">Importer un fichier</h2>
                <p className="text-[11.5px] text-ink-muted">Depuis votre ordinateur</p>
              </div>
            </div>
            <span className="rounded-full bg-surface-muted px-2.5 py-1 text-[10px] font-semibold text-ink-muted">
              Jusqu’à {config.limits.max_file_size_mb >= 1024
                ? `${(config.limits.max_file_size_mb / 1024).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} Go`
                : `${config.limits.max_file_size_mb} Mo`}
            </span>
          </div>

          <div
            onDragOver={(event) => {
              event.preventDefault()
              setDragging(true)
            }}
            onDragLeave={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false)
            }}
            onDrop={onDrop}
            className={cn(
              'relative mt-5 flex flex-1 flex-col items-center justify-center overflow-hidden rounded-2xl border border-dashed px-5 py-9 text-center transition-all duration-300 sm:px-8',
              dragging
                ? 'border-brand bg-brand-50 shadow-[inset_0_0_0_1px_rgba(89,85,232,0.18)]'
                : file
                  ? 'border-line bg-surface-soft'
                  : 'border-line bg-surface-soft hover:border-brand/40 hover:bg-surface-soft',
            )}
          >
            <div className="soft-grid pointer-events-none absolute inset-0 opacity-60 [mask-image:radial-gradient(circle_at_center,black,transparent_72%)]" />
            <div className="relative flex flex-col items-center">
              {file ? (
                <>
                  <div className="relative grid size-[68px] place-items-center rounded-2xl bg-surface text-brand shadow-[0_16px_32px_-20px_rgba(89,85,232,0.55)] ring-1 ring-line">
                    <FileVideo2 className="size-8" strokeWidth={1.7} />
                    <span className="absolute -bottom-1.5 -right-1.5 grid size-6 place-items-center rounded-full bg-success text-white ring-2 ring-line/60">
                      <CheckCircle2 className="size-3.5" />
                    </span>
                  </div>
                  <div className="mt-5 max-w-full">
                    <p className="mx-auto max-w-[340px] truncate text-[14px] font-bold text-ink">
                      {file.name}
                    </p>
                    <p className="mt-1 text-[12px] text-ink-muted">
                      {formatBytes(file.size)} · prêt à être transcrit
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    disabled={uploading}
                    className="mt-3 text-[11.5px] font-semibold text-brand-700 underline-offset-4 hover:underline disabled:opacity-50"
                  >
                    Choisir un autre fichier
                  </button>
                </>
              ) : (
                <>
                  <div className="relative grid size-[68px] place-items-center rounded-2xl border border-line bg-surface text-brand shadow-[0_16px_32px_-22px_rgba(89,85,232,0.4)]">
                    <UploadCloud className="size-8" strokeWidth={1.7} />
                  </div>
                  <h3 className="mt-5 text-[17px] font-bold tracking-[-0.03em] text-ink">
                    Glissez votre vidéo ici
                  </h3>
                  <p className="mt-1.5 max-w-[330px] text-[12.5px] leading-6 text-ink-muted">
                    Déposez un enregistrement de réunion ou sélectionnez un fichier depuis
                    votre ordinateur.
                  </p>
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    className={buttonClasses({ size: 'md', className: 'mt-5' })}
                  >
                    <FileVideo2 className="size-4" />
                    Parcourir
                  </button>
                </>
              )}
              <input
                ref={fileInputRef}
                type="file"
                accept={ACCEPTED.join(',')}
                className="hidden"
                onChange={(event) => {
                  validateAndSetFile(event.target.files?.[0])
                  event.target.value = ''
                }}
              />
            </div>
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1.5">
              {config.accepted_formats.map((format) => (
                <span
                  key={format}
                  className="rounded-md border border-line bg-surface px-2 py-1 font-mono text-[10px] font-medium text-ink-muted"
                >
                  {format}
                </span>
              ))}
            </div>
            <span className="inline-flex items-center gap-1.5 text-[10.5px] text-ink-faint">
              <Clock3 className="size-3" />
              Durée max. {formatDurationHuman(config.limits.max_duration_minutes * 60)}
            </span>
          </div>

          {file ? (
            <div className="mt-4">
              {uploading ? (
                <div>
                  <div className="flex items-center justify-between text-[11px] font-medium text-ink-soft">
                    <span className="inline-flex items-center gap-1.5">
                      <LoaderCircle className="size-3.5 animate-spin text-brand" />
                      Envoi de la vidéo…
                    </span>
                    <span className="tabular-nums text-ink-muted">{uploadProgress} %</span>
                  </div>
                  <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-muted">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-brand to-brand-secondary transition-[width] duration-300"
                      style={{ width: `${Math.max(2, uploadProgress)}%` }}
                    />
                  </div>
                </div>
              ) : (
                <div className="flex items-center gap-2.5">
                  <Button
                    type="button"
                    onClick={startUpload}
                    className="flex-1"
                    loading={uploading}
                  >
                    Lancer la transcription
                    <ArrowRight className="size-4" />
                  </Button>
                  <Button
                    variant="secondary"
                    type="button"
                    size="md"
                    onClick={() => setFile(null)}
                    aria-label="Retirer le fichier"
                  >
                    <X className="size-4" />
                  </Button>
                </div>
              )}
            </div>
          ) : null}
        </section>

        {/* YouTube */}
        <section className="surface flex flex-col p-5 sm:p-6">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-2.5">
              <span className="grid size-9 place-items-center rounded-xl bg-youtube/10 text-youtube">
                <Youtube className="size-[18px]" />
              </span>
              <div>
                <h2 className="text-[15px] font-bold text-ink">Depuis YouTube</h2>
                <p className="text-[11.5px] text-ink-muted">Vidéo publique ou non répertoriée</p>
              </div>
            </div>
            <Link2 className="size-4 text-ink-faint" />
          </div>

          <div className="mt-5">
            <label
              htmlFor="youtube-url"
              className="text-[11px] font-bold uppercase tracking-[0.1em] text-ink-muted"
            >
              Lien de la vidéo
            </label>
            <div className="relative mt-2">
              <span className="pointer-events-none absolute inset-y-0 left-3.5 flex items-center text-ink-faint">
                <Link2 className="size-4" />
              </span>
              <input
                id="youtube-url"
                type="url"
                inputMode="url"
                value={youtubeUrl}
                onChange={(event) => setYoutubeUrl(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') void startYoutube()
                }}
                placeholder="https://www.youtube.com/watch?v=..."
                className="h-12 w-full rounded-xl border border-line bg-surface-soft pl-10 pr-3 text-[13px] text-ink shadow-[inset_0_1px_2px_rgba(23,23,45,0.02)] outline-none transition placeholder:text-ink-faint focus:border-brand/50 focus:bg-surface focus:ring-4 focus:ring-brand/10"
                disabled={youtubeLoading}
              />
            </div>
            <p className="mt-2.5 text-[11px] leading-5 text-ink-muted">
              Le serveur valide le domaine puis télécharge la vidéo avec{' '}
              <code className="rounded bg-surface-muted px-1 py-0.5 font-mono text-[10px]">yt-dlp</code>{' '}
              avant de lancer la transcription.
            </p>
            <Button
              type="button"
              onClick={() => void startYoutube()}
              loading={youtubeLoading}
              className="mt-4 w-full"
              size="lg"
            >
              {youtubeLoading ? 'Préparation…' : 'Transcrire'}
              {!youtubeLoading ? <ArrowRight className="size-4" /> : null}
            </Button>
          </div>

          <div className="my-5 flex items-center gap-3">
            <span className="h-px flex-1 bg-line" />
            <span className="text-[9.5px] font-semibold uppercase tracking-[0.14em] text-ink-faint">
              ou import direct
            </span>
            <span className="h-px flex-1 bg-line" />
          </div>

          <div className="rounded-xl border border-line bg-surface-soft p-3.5">
            <div className="flex items-start gap-2.5">
              <span className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-lg bg-surface text-brand shadow-sm ring-1 ring-line">
                <AudioLines className="size-3.5" />
              </span>
              <div>
                <p className="text-[11.5px] font-semibold text-ink">
                  Un seul pipeline, quelle que soit la source
                </p>
                <p className="mt-0.5 text-[10.5px] leading-5 text-ink-muted">
                  Vérification FFprobe, extraction audio 16 kHz, transcription locale puis
                  sauvegarde dans votre bibliothèque.
                </p>
              </div>
            </div>
          </div>

          <div className="mt-auto flex items-center gap-1.5 pt-4 text-[10px] text-ink-faint">
            <LockKeyhole className="size-3" />
            Aucun contenu transmis à un service tiers de transcription.
          </div>
        </section>
      </div>

      <VocabularyCard
        extra={extraVocabulary}
        onExtraChange={setExtraVocabulary}
        disabled={uploading || youtubeLoading}
      />

      <section className="surface mt-5 flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6">
        <div>
          <label htmlFor="import-folder" className="text-[15px] font-bold text-ink">
            Dossier
          </label>
          <p className="text-[11.5px] text-ink-muted">
            Facultatif. Un dossier relié à Open WebUI y recevra la transcription terminée.
          </p>
        </div>
        <FolderSelect
          id="import-folder"
          className="sm:max-w-xs"
          value={folderId}
          onChange={setFolderId}
          disabled={uploading || youtubeLoading}
        />
      </section>

      <div className="mt-5 flex flex-col gap-3 rounded-2xl border border-line bg-[linear-gradient(100deg,#F4F3FF_0%,#FAFAFF_52%,#F2F7FF_100%)] dark:bg-[linear-gradient(100deg,#19182C_0%,#151624_52%,#131A29_100%)] px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:px-5">
        <div className="flex items-start gap-3">
          <span className="grid size-8 shrink-0 place-items-center rounded-xl bg-surface text-brand shadow-sm ring-1 ring-line">
            <ShieldCheck className="size-4" />
          </span>
          <div>
            <p className="text-[12.5px] font-bold text-ink">Transcription 100 % locale</p>
            <p className="mt-0.5 text-[11px] leading-5 text-ink-muted">
              La progression est enregistrée en backend : vous pouvez fermer ou actualiser la
              page. Le premier traitement peut télécharger le modèle Whisper (plusieurs
              centaines de Mo).
            </p>
          </div>
        </div>
        <span className="ml-11 inline-flex shrink-0 items-center gap-1.5 text-[10.5px] font-semibold text-brand-700 sm:ml-0">
          <Sparkles className="size-3.5" />
          Prêt à transcrire
        </span>
      </div>

      {recent.data && recent.data.items.length > 0 ? (
        <section className="mt-10">
          <div className="flex items-end justify-between gap-4">
            <div>
              <h2 className="text-[18px] font-bold tracking-[-0.03em] text-ink">
                Reprendre une transcription
              </h2>
              <p className="mt-1 text-[12px] text-ink-muted">
                Vos {recent.data.total} élément{recent.data.total > 1 ? 's' : ''} stocké
                {recent.data.total > 1 ? 's' : ''} localement.
              </p>
            </div>
            <Link
              to="/transcriptions"
              className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-brand-700 hover:text-brand-800"
            >
              Tout voir
              <ArrowRight className="size-3.5" />
            </Link>
          </div>
          <div className="mt-3 grid gap-2.5 md:grid-cols-3">
            {recent.data.items.map((item) => (
              <Link
                key={item.id}
                to={`/transcriptions/${item.id}`}
                className="group flex min-w-0 items-center gap-3 overflow-hidden rounded-2xl border border-line bg-surface/80 p-3.5 shadow-[0_10px_24px_-28px_rgba(38,37,84,0.5)] transition hover:-translate-y-0.5 hover:border-line hover:bg-surface hover:shadow-card"
              >
                <div className="relative h-12 w-16 shrink-0 overflow-hidden rounded-lg bg-[linear-gradient(135deg,#E9E7FF,#F2F7FF)] dark:bg-[linear-gradient(135deg,#1B1A30,#151C2A)]">
                  {item.thumbnail_url ? (
                    <img
                      src={item.thumbnail_url}
                      alt=""
                      className="h-full w-full object-cover"
                      loading="lazy"
                    />
                  ) : (
                    <div className="grid h-full w-full place-items-center text-brand/50">
                      <FileVideo2 className="size-5" />
                    </div>
                  )}
                </div>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[12.5px] font-semibold text-ink group-hover:text-brand-800">
                    {item.title}
                  </p>
                  <div className="mt-1 flex items-center gap-2 text-[10px] text-ink-muted">
                    <span>{formatDate(item.created_at)}</span>
                    <span className="size-0.5 rounded-full bg-ink-faint" />
                    <span>{formatClock(item.duration_seconds ?? 0)}</span>
                    <span className="size-0.5 rounded-full bg-ink-faint" />
                    <span>{sourceLabel(item.source)}</span>
                  </div>
                </div>
                <StatusBadge status={item.status} compact className="hidden shrink-0 sm:inline-flex" />
              </Link>
            ))}
          </div>
        </section>
      ) : null}

      <Modal
        open={Boolean(duplicate)}
        onClose={() => setDuplicate(null)}
        title="Cette vidéo a déjà été importée"
        description="Inutile de relancer un traitement : la transcription existante est déjà disponible dans votre bibliothèque."
        footer={
          <>
            <Button variant="secondary" onClick={() => setDuplicate(null)}>
              Annuler
            </Button>
            <Button
              onClick={() => {
                if (duplicate) navigate(`/transcriptions/${duplicate.id}`)
              }}
            >
              Ouvrir la transcription
              <ArrowRight className="size-4" />
            </Button>
          </>
        }
      >
        {duplicate ? (
          <div className="rounded-2xl border border-line bg-surface-soft p-4">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="truncate text-[13px] font-bold text-ink">{duplicate.title}</p>
                <p className="mt-1 text-[10.5px] text-ink-muted">Déjà présente localement</p>
              </div>
              <StatusBadge status={duplicate.status} />
            </div>
          </div>
        ) : null}
      </Modal>
    </div>
  )
}
