import { Link } from 'react-router-dom'
import {
  ArrowUpRight,
  FileVideo2,
  Languages,
  LoaderCircle,
  RotateCcw,
  Trash2,
  UploadCloud,
  Youtube,
} from 'lucide-react'

import type { TranscriptionSummary } from '../lib/types'
import {
  formatClock,
  formatDate,
  formatDurationHuman,
  initials,
  languageName,
} from '../lib/format'
import { StatusBadge } from './StatusBadge'
import { cn } from '../lib/utils'
import { useRetryTranscription } from '../hooks/useRetryTranscription'

export function TranscriptionCard({
  item,
  onDelete,
}: {
  item: TranscriptionSummary
  onDelete: (item: TranscriptionSummary) => void
}) {
  const retry = useRetryTranscription(item.id)
  return (
    <article className="group relative flex flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-[0_1px_2px_rgba(23,23,45,0.025),0_14px_36px_-32px_rgba(38,37,84,0.5)] transition-all duration-300 hover:-translate-y-1 hover:border-line hover:shadow-lift">
      <Link
        to={`/transcriptions/${item.id}`}
        className="absolute inset-0 z-10 rounded-2xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60 focus-visible:ring-offset-2"
        aria-label={`Ouvrir ${item.title}`}
      />
      <div className="relative aspect-[16/9] overflow-hidden bg-surface-muted">
        {item.thumbnail_url ? (
          <img
            src={item.thumbnail_url}
            alt=""
            loading="lazy"
            className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.025]"
          />
        ) : (
          <div className="relative grid h-full w-full place-items-center overflow-hidden bg-[linear-gradient(140deg,#E8E5FF_0%,#F3F1FF_48%,#EAF2FF_100%)] dark:bg-[linear-gradient(140deg,#1C1A36_0%,#17172A_48%,#151D2C_100%)]">
            <div className="soft-grid absolute inset-0 opacity-70" />
            <div className="relative flex flex-col items-center">
              <span className="font-display text-[28px] font-extrabold tracking-[-0.04em] text-brand/35">
                {initials(item.title)}
              </span>
              <FileVideo2 className="mt-1.5 size-5 text-brand/35" />
            </div>
          </div>
        )}
        <div className="absolute inset-x-0 top-0 flex items-start justify-between bg-gradient-to-b from-[#17172D]/25 to-transparent p-3">
          <StatusBadge status={item.status} />
          <div className="flex gap-1.5">
            {item.status === 'failed' ? (
              <button
                type="button"
                disabled={retry.isPending}
                onClick={(event) => {
                  event.preventDefault()
                  event.stopPropagation()
                  retry.mutate()
                }}
                className="z-20 inline-flex h-8 items-center gap-1.5 rounded-lg bg-surface/90 px-2.5 text-[11px] font-semibold text-brand-700 shadow-sm backdrop-blur transition hover:bg-surface disabled:opacity-60"
              >
                {retry.isPending ? (
                  <LoaderCircle className="size-3.5 animate-spin" />
                ) : (
                  <RotateCcw className="size-3.5" />
                )}
                Relancer
              </button>
            ) : null}
            <button
              type="button"
              onClick={(event) => {
                event.preventDefault()
                event.stopPropagation()
                onDelete(item)
              }}
              className="z-20 grid size-8 place-items-center rounded-lg bg-surface/90 text-ink-soft opacity-100 shadow-sm backdrop-blur transition hover:bg-surface hover:text-danger focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100"
              aria-label={`Supprimer ${item.title}`}
            >
              <Trash2 className="size-3.5" />
            </button>
          </div>
        </div>
        {item.duration_seconds !== null ? (
          <span className="absolute bottom-3 right-3 rounded-md bg-[#17172D]/80 px-1.5 py-0.5 font-mono text-[10px] font-medium tabular-nums text-white backdrop-blur">
            {formatClock(item.duration_seconds)}
          </span>
        ) : null}
      </div>

      <div className="flex flex-1 flex-col p-4">
        <div className="flex items-center gap-2 text-[10px] font-medium text-ink-muted">
          <span className="inline-flex items-center gap-1">
            {item.source === 'youtube' ? (
              <Youtube className="size-3 text-youtube" />
            ) : (
              <UploadCloud className="size-3 text-brand" />
            )}
            {item.source === 'youtube' ? 'YouTube' : 'Upload'}
          </span>
          <span className="size-0.5 rounded-full bg-ink-faint" />
          <span>{formatDate(item.created_at)}</span>
        </div>

        <h3 className="mt-2 line-clamp-2 min-h-[2.6rem] text-[14px] font-bold leading-[1.35] tracking-[-0.015em] text-ink transition-colors group-hover:text-brand-800">
          {item.title}
        </h3>

        <div className="mt-auto flex items-center justify-between gap-2 pt-4">
          <div className="flex min-w-0 items-center gap-2.5 text-[10.5px] text-ink-muted">
            <span className="inline-flex items-center gap-1">
              <Languages className="size-3" />
              {item.language_code ? languageName(item.language_code) : 'Langue en attente'}
            </span>
            {item.segment_count > 0 ? (
              <>
                <span className="size-0.5 rounded-full bg-ink-faint" />
                <span>{item.segment_count} seg.</span>
              </>
            ) : null}
          </div>
          <span
            className={cn(
              'grid size-7 shrink-0 place-items-center rounded-lg bg-surface-muted text-ink-muted transition-colors group-hover:bg-brand-soft group-hover:text-brand-700',
            )}
          >
            <ArrowUpRight className="size-3.5" />
          </span>
        </div>
      </div>
    </article>
  )
}

export function LibrarySkeleton() {
  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {Array.from({ length: 6 }).map((_, index) => (
        <div
          key={index}
          className="overflow-hidden rounded-2xl border border-line bg-surface p-0"
        >
          <div className="skeleton aspect-[16/9] rounded-none" />
          <div className="space-y-3 p-4">
            <div className="skeleton h-2.5 w-24" />
            <div className="skeleton h-3.5 w-11/12" />
            <div className="skeleton h-3.5 w-2/3" />
            <div className="flex justify-between pt-2">
              <div className="skeleton h-2.5 w-20" />
              <div className="skeleton size-7 rounded-lg" />
            </div>
          </div>
        </div>
      ))}
    </div>
  )
}

export function EmptyLibrary({
  query,
  onReset,
}: {
  query?: string
  onReset?: () => void
}) {
  return (
    <div className="surface flex flex-col items-center px-6 py-16 text-center">
      <div className="relative grid size-16 place-items-center rounded-2xl bg-brand-soft text-brand">
        <span className="soft-grid absolute inset-0 rounded-2xl opacity-60" />
        <FileVideo2 className="relative size-7" />
      </div>
      <h2 className="mt-5 text-[18px] font-bold tracking-[-0.03em] text-ink">
        {query ? 'Aucun résultat' : 'Votre bibliothèque est vide'}
      </h2>
      <p className="mt-2 max-w-sm text-[12.5px] leading-6 text-ink-muted">
        {query
          ? `Aucune transcription ne correspond à « ${query} ». Essayez un autre terme.`
          : 'Importez votre première réunion pour retrouver ici la vidéo, la transcription horodatée et les exports.'}
      </p>
      {query ? (
        <button
          type="button"
          onClick={onReset}
          className="mt-5 text-[12px] font-semibold text-brand-700 hover:underline"
        >
          Effacer la recherche
        </button>
      ) : (
        <Link
          to="/"
          className="mt-6 inline-flex h-10 items-center gap-2 rounded-xl bg-brand px-4 text-[13px] font-semibold text-white shadow-glow transition hover:bg-brand-600"
        >
          Nouvelle transcription
          <ArrowUpRight className="size-3.5" />
        </Link>
      )}
    </div>
  )
}

export function formatLibraryDuration(seconds: number | null) {
  return formatDurationHuman(seconds)
}
