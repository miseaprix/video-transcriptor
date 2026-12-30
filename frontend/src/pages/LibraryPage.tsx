import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import {
  AlertCircle,
  ArrowDownUp,
  Database,
  Plus,
  Search,
  Trash2,
  X,
} from 'lucide-react'

import { ApiError, deleteTranscription, listTranscriptions } from '../lib/api'
import { useDebouncedValue } from '../hooks/useDebouncedValue'
import type { TranscriptionSummary } from '../lib/types'
import {
  EmptyLibrary,
  LibrarySkeleton,
  TranscriptionCard,
} from '../components/TranscriptionCard'
import { Button } from '../components/Button'
import { Modal } from '../components/Modal'
import { cn } from '../lib/utils'
import { FolderSelect } from '../components/Folders'

export function LibraryPage() {
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState<'recent' | 'oldest'>('recent')
  // In the address, to come from a folder. None: every folder; 'none': those without one.
  const [params, setParams] = useSearchParams()
  const folder = params.get('dossier')
  const setFolder = (value: string | null) =>
    setParams(value ? { dossier: value } : {}, { replace: true })
  const [deleteTarget, setDeleteTarget] = useState<TranscriptionSummary | null>(null)
  const [deleting, setDeleting] = useState(false)
  const debouncedSearch = useDebouncedValue(search, 300)
  const queryClient = useQueryClient()

  const query = useQuery({
    queryKey: ['transcriptions', debouncedSearch, sort, folder],
    queryFn: () =>
      listTranscriptions({ q: debouncedSearch, sort, limit: 200, folder: folder ?? undefined }),
    placeholderData: (previous) => previous,
    refetchInterval: (current) =>
      current.state.data?.items.some(
        (item) => item.status === 'processing' || item.status === 'queued',
      )
        ? 5000
        : false,
  })

  const total = query.data?.total ?? 0
  const isFiltering = debouncedSearch.trim().length > 0 || folder !== null

  const confirmDelete = async () => {
    if (!deleteTarget) return
    setDeleting(true)
    try {
      await deleteTranscription(deleteTarget.id)
      toast.success('Transcription supprimée', {
        description: 'La vidéo et les fichiers locaux associés ont été supprimés.',
      })
      setDeleteTarget(null)
      await queryClient.invalidateQueries({ queryKey: ['transcriptions'] })
    } catch (error) {
      toast.error('Suppression impossible', {
        description:
          error instanceof ApiError ? error.message : 'Une erreur inattendue est survenue.',
      })
    } finally {
      setDeleting(false)
    }
  }

  return (
    <div className="pb-10">
      <div className="animate-fade-up">
        <div className="eyebrow">
          <Database className="size-3" />
          Bibliothèque locale
        </div>
        <div className="mt-5 flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="text-[32px] font-extrabold leading-tight tracking-[-0.045em] text-ink sm:text-[40px]">
              Mes transcriptions
            </h1>
            <p className="mt-2 max-w-xl text-[13.5px] leading-6 text-ink-soft">
              Retrouvez vos réunions transcrites, leur vidéo et leurs exports. Tout est
              conservé dans votre base locale.
            </p>
          </div>
          <Link
            to="/"
            className="inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-xl bg-brand px-4 text-[13px] font-semibold text-white shadow-[0_10px_24px_-12px_rgba(89,85,232,0.9)] transition hover:bg-brand-600"
          >
            <Plus className="size-4" />
            Nouvelle transcription
          </Link>
        </div>
      </div>

      <div className="mt-8 flex flex-col gap-3 rounded-2xl border border-line bg-surface/80 p-3 shadow-[0_12px_30px_-30px_rgba(38,37,84,0.5)] backdrop-blur sm:flex-row sm:items-center sm:justify-between">
        <div className="relative w-full sm:max-w-md">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-ink-faint" />
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Rechercher un titre ou un passage…"
            className="h-10 w-full rounded-xl border border-transparent bg-surface-muted pl-10 pr-9 text-[12.5px] text-ink outline-none transition placeholder:text-ink-faint focus:border-brand/30 focus:bg-surface focus:ring-4 focus:ring-brand/10"
            aria-label="Rechercher dans les transcriptions"
          />
          {search ? (
            <button
              type="button"
              onClick={() => setSearch('')}
              className="absolute right-2.5 top-1/2 grid size-6 -translate-y-1/2 place-items-center rounded-md text-ink-muted hover:bg-surface-muted hover:text-ink"
              aria-label="Effacer la recherche"
            >
              <X className="size-3.5" />
            </button>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 sm:justify-end">
          <label className="sr-only" htmlFor="library-folder">
            Filtrer par dossier
          </label>
          <FolderSelect
            id="library-folder"
            className="h-9 w-auto min-w-40 text-[12px]"
            emptyLabel="Tous les dossiers"
            value={folder === 'none' ? null : folder}
            onChange={setFolder}
          />
          {folder === null ? (
            <button
              type="button"
              onClick={() => setFolder('none')}
              className="rounded-lg px-2 py-1.5 text-[10.5px] font-semibold text-ink-muted hover:text-ink-soft"
            >
              Sans dossier
            </button>
          ) : folder === 'none' ? (
            <button
              type="button"
              onClick={() => setFolder(null)}
              className="inline-flex items-center gap-1 rounded-lg bg-brand-soft px-2 py-1.5 text-[10.5px] font-semibold text-brand-700"
              aria-pressed
            >
              Sans dossier
              <X className="size-3" />
            </button>
          ) : null}
          <span className="inline-flex items-center gap-1.5 text-[10.5px] text-ink-muted">
            <Database className="size-3" />
            <strong className="font-semibold text-ink-soft">{total}</strong>
            {total > 1 ? 'éléments' : 'élément'} stocké{total > 1 ? 's' : ''} localement
          </span>
          <div className="flex items-center gap-1 rounded-xl bg-surface-muted p-1">
            <ArrowDownUp className="ml-1.5 size-3 text-ink-faint" />
            {(
              [
                ['recent', 'Récentes'],
                ['oldest', 'Anciennes'],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setSort(value)}
                className={cn(
                  'rounded-lg px-2.5 py-1.5 text-[10.5px] font-semibold transition',
                  sort === value
                    ? 'bg-surface text-ink shadow-sm'
                    : 'text-ink-muted hover:text-ink-soft',
                )}
                aria-pressed={sort === value}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="mt-5">
        {query.isLoading && !query.data ? (
          <LibrarySkeleton />
        ) : query.isError && !query.data ? (
          <div
            role="alert"
            className="surface flex flex-col items-center px-6 py-14 text-center"
          >
            <span className="grid size-12 place-items-center rounded-2xl bg-danger-soft text-danger">
              <AlertCircle className="size-5" />
            </span>
            <h2 className="mt-4 text-[17px] font-bold text-ink">Bibliothèque indisponible</h2>
            <p className="mt-2 max-w-sm text-[12.5px] leading-6 text-ink-muted">
              Impossible de charger vos transcriptions. Vérifiez que le backend est démarré,
              puis réessayez.
            </p>
            <Button variant="secondary" className="mt-5" onClick={() => void query.refetch()}>
              Réessayer
            </Button>
          </div>
        ) : query.data && query.data.items.length > 0 ? (
          <>
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {query.data.items.map((item) => (
                <TranscriptionCard key={item.id} item={item} onDelete={setDeleteTarget} />
              ))}
            </div>
            {query.isFetching ? (
              <div className="mt-4 text-center text-[10px] text-ink-faint">
                Actualisation de la bibliothèque…
              </div>
            ) : null}
          </>
        ) : (
          <EmptyLibrary
            query={isFiltering ? debouncedSearch.trim() || 'ce dossier' : undefined}
            onReset={() => {
              setSearch('')
              setFolder(null)
            }}
          />
        )}
      </div>

      <Modal
        open={Boolean(deleteTarget)}
        onClose={() => {
          if (!deleting) setDeleteTarget(null)
        }}
        title="Supprimer cette transcription ?"
        description="La vidéo, l’audio, la miniature, les sous-titres et toute la transcription seront supprimés définitivement de cet appareil."
        tone="danger"
        footer={
          <>
            <Button
              variant="secondary"
              onClick={() => setDeleteTarget(null)}
              disabled={deleting}
            >
              Annuler
            </Button>
            <Button variant="danger" onClick={() => void confirmDelete()} loading={deleting}>
              <Trash2 className="size-4" />
              Supprimer définitivement
            </Button>
          </>
        }
      >
        {deleteTarget ? (
          <div className="flex items-center gap-3 rounded-xl border border-line bg-surface-soft p-3">
            <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-surface text-danger ring-1 ring-line">
              <Trash2 className="size-4" />
            </span>
            <p className="min-w-0 flex-1 truncate text-[12.5px] font-semibold text-ink">
              {deleteTarget.title}
            </p>
          </div>
        ) : null}
      </Modal>
    </div>
  )
}
