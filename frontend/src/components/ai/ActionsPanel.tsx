import { useCallback, useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  CalendarClock,
  Check,
  ClipboardList,
  Pencil,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  UserRound,
} from 'lucide-react'

import {
  ApiError,
  addAiItem,
  deleteAiItem,
  generateActions,
  updateAiItem,
} from '../../lib/api'
import { formatTimestamp } from '../../lib/format'
import { ownerName, splitOwners } from '../../lib/message'
import type { AiItem, AiState } from '../../lib/types'
import { cn } from '../../lib/utils'
import { isActive } from '../../hooks/useAiState'
import { Button } from '../Button'
import { Modal } from '../Modal'
import { useVoices } from '../Voices'
import { OwnerDialog } from './OwnerDialog'
import { ResultTools } from './ResultTools'
import {
  EmptyState,
  ExternalNotice,
  JobFailure,
  JobProgress,
  NotConfigured,
  OutdatedNotice,
  ResultFooter,
  TimeButton,
  errorText,
  fieldClasses,
  showError,
} from './shared'

type Kind = AiItem['kind']
type Editing = { kind: Kind; item: AiItem | null }

const iconButtonClasses =
  'grid size-9 shrink-0 place-items-center rounded-lg text-ink-muted transition hover:bg-surface-muted hover:text-ink'

function ItemForm({
  transcriptionId,
  editing,
  currentTime,
  onClose,
  onSaved,
}: {
  transcriptionId: string
  editing: Editing
  currentTime: number
  onClose: () => void
  onSaved: () => void
}) {
  const { item, kind } = editing
  const [text, setText] = useState(item?.text ?? '')
  const [owner, setOwner] = useState(item?.owner ?? '')
  // Saving another field must not decide on an owner which is only proposed.
  const ownerChanged = !item || owner !== (item.owner ?? '')
  const [due, setDue] = useState(item?.due ?? '')
  // The position of the video when the form was opened.
  const [position] = useState(currentTime)
  const [withTime, setWithTime] = useState(position > 0)

  const save = useMutation({
    mutationFn: () => {
      const values = {
        text,
        ...(kind === 'action' ? { due } : {}),
        ...(ownerChanged ? { owner } : {}),
      }
      return item
        ? updateAiItem(transcriptionId, item.id, values)
        : addAiItem(transcriptionId, { ...values, kind, ...(withTime ? { start: position } : {}) })
    },
    onSuccess: () => {
      onSaved()
      onClose()
    },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    save.mutate()
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <label className="block text-[12px] font-semibold text-ink-soft">
        {kind === 'action' ? 'Action' : 'Décision'}
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          rows={3}
          maxLength={1000}
          required
          className={fieldClasses}
        />
      </label>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block text-[12px] font-semibold text-ink-soft">
          Responsables
          <input
            value={owner}
            onChange={(event) => setOwner(event.target.value)}
            maxLength={200}
            placeholder={
              item?.proposed_owner ? `Proposé : ${item.proposed_owner}` : 'Noms, avec des virgules'
            }
            className={fieldClasses}
          />
        </label>
        {kind === 'action' ? (
          <label className="block text-[12px] font-semibold text-ink-soft">
            Échéance
            <input
              value={due}
              onChange={(event) => setDue(event.target.value)}
              maxLength={200}
              placeholder="Non précisée"
              className={fieldClasses}
            />
          </label>
        ) : null}
      </div>
      {!item && position > 0 ? (
        <label className="flex items-center gap-2.5 text-[13px] text-ink-soft">
          <input
            type="checkbox"
            checked={withTime}
            onChange={(event) => setWithTime(event.target.checked)}
            className="size-4 accent-brand"
          />
          Rattacher au passage actuel de la vidéo ({formatTimestamp(position)})
        </label>
      ) : null}
      {save.isError ? (
        <p role="alert" className="text-[12.5px] text-danger">
          {errorText(save.error)}
        </p>
      ) : null}
      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <Button type="button" variant="secondary" onClick={onClose}>
          Annuler
        </Button>
        <Button type="submit" loading={save.isPending} disabled={!text.trim()}>
          Enregistrer
        </Button>
      </div>
    </form>
  )
}

function ProposedOwner({
  name,
  byName,
  start,
  onJump,
  pending,
  onDecide,
}: {
  name: string
  byName: boolean
  start: number
  onJump: (seconds: number) => void
  pending: boolean
  onDecide: (owner: string) => void
}) {
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-ink-muted">
      <span className="inline-flex min-w-0 items-center gap-1">
        <UserRound className="size-3.5 shrink-0" aria-hidden />
        <span className="min-w-0 break-words">
          <strong className="font-semibold text-ink-soft">{name}</strong> ?{' '}
          <button
            type="button"
            onClick={() => onJump(start)}
            className="underline decoration-line-strong underline-offset-2 transition hover:text-ink"
          >
            {byName ? 'nom prononcé dans ce passage' : 'proposé d’après la voix'}
          </button>
        </span>
      </span>
      <span className="flex">
        <Button
          variant="ghost"
          size="sm"
          disabled={pending}
          aria-label={`Confirmer ${name} comme responsable`}
          onClick={() => onDecide(ownerName(name))}
        >
          Confirmer
        </Button>
        <Button
          variant="ghost"
          size="sm"
          disabled={pending}
          aria-label={`Ne pas proposer ${name} comme responsable`}
          onClick={() => onDecide('')}
        >
          Retirer
        </Button>
      </span>
    </div>
  )
}

export function ActionsPanel({
  transcriptionId,
  title,
  state,
  currentTime,
  onJump,
}: {
  transcriptionId: string
  title: string
  state: AiState
  currentTime: number
  onJump: (seconds: number) => void
}) {
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState<Editing | null>(null)
  const [assigning, setAssigning] = useState<AiItem | null>(null)
  const voices = useVoices(transcriptionId).data
  const [removing, setRemoving] = useState<AiItem | null>(null)
  const [conflict, setConflict] = useState<number | null>(null)
  const closeEditor = useCallback(() => setEditing(null), [])
  const closeRemoval = useCallback(() => setRemoving(null), [])
  const closeConflict = useCallback(() => setConflict(null), [])
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ['ai', transcriptionId] })

  const generate = useMutation({
    mutationFn: (existing: 'ask' | 'keep' | 'replace') =>
      generateActions(transcriptionId, existing),
    onSuccess: (job) => {
      setConflict(null)
      queryClient.setQueryData<AiState>(['ai', transcriptionId], (old) =>
        old ? { ...old, jobs: { ...old.jobs, actions: job } } : old,
      )
    },
    onError: (error) => {
      if (error instanceof ApiError && error.code === 'ai_items_modified') {
        setConflict(Number(error.details.modified))
      } else {
        showError('Génération impossible')(error)
      }
    },
  })
  const toggle = useMutation({
    mutationFn: (item: AiItem) => updateAiItem(transcriptionId, item.id, { done: !item.done }),
    onMutate: (item) =>
      queryClient.setQueryData<AiState>(['ai', transcriptionId], (old) =>
        old
          ? {
              ...old,
              items: old.items.map((other) =>
                other.id === item.id ? { ...other, done: !item.done } : other,
              ),
            }
          : old,
      ),
    onError: showError('Modification impossible'),
    onSettled: refresh,
  })
  const decideOwner = useMutation({
    mutationFn: ({ item, owner }: { item: AiItem; owner: string }) =>
      updateAiItem(transcriptionId, item.id, { owner }),
    onError: showError('Modification impossible'),
    onSettled: refresh,
  })
  const remove = useMutation({
    mutationFn: (item: AiItem) => deleteAiItem(transcriptionId, item.id),
    onSuccess: () => setRemoving(null),
    onError: showError('Suppression impossible'),
    onSettled: refresh,
  })

  const job = state.jobs.actions
  const active = isActive(job)
  const { actions: document, items } = state
  // Named voices first, then the names already used in this list.
  const people = [
    ...(voices?.people ?? []).filter((person) => person.named).map((person) => person.label),
    ...items.flatMap((item) => splitOwners(item.owner)),
  ]
  const actions = items.filter((item) => item.kind === 'action')
  const decisions = items.filter((item) => item.kind === 'decision')
  const done = actions.filter((item) => item.done).length

  const notice =
    job && active ? (
      <JobProgress transcriptionId={transcriptionId} job={job} />
    ) : job && (job.status === 'failed' || job.status === 'cancelled') ? (
      <JobFailure job={job}>{document ? 'La liste précédente est conservée.' : null}</JobFailure>
    ) : null

  const dialogs = (
    <>
      {assigning ? (
        <OwnerDialog
          transcriptionId={transcriptionId}
          item={assigning}
          people={people}
          onClose={() => setAssigning(null)}
          onSaved={refresh}
        />
      ) : null}
      <Modal
        open={editing !== null}
        onClose={closeEditor}
        title={
          editing?.item
            ? 'Corriger'
            : editing?.kind === 'decision'
              ? 'Ajouter une décision'
              : 'Ajouter une action'
        }
      >
        {editing ? (
          <ItemForm
            transcriptionId={transcriptionId}
            editing={editing}
            currentTime={currentTime}
            onClose={closeEditor}
            onSaved={refresh}
          />
        ) : null}
      </Modal>
      <Modal
        open={removing !== null}
        onClose={closeRemoval}
        tone="danger"
        title={removing?.kind === 'decision' ? 'Supprimer cette décision ?' : 'Supprimer cette action ?'}
        description={removing?.text}
        footer={
          <>
            <Button variant="secondary" onClick={closeRemoval}>
              Annuler
            </Button>
            <Button
              variant="danger"
              loading={remove.isPending}
              onClick={() => removing && remove.mutate(removing)}
            >
              Supprimer
            </Button>
          </>
        }
      />
      <Modal
        open={conflict !== null}
        onClose={closeConflict}
        title="Que faire de vos modifications ?"
        description={`Vous avez ajouté, corrigé, coché ou supprimé ${conflict ?? 0} élément${(conflict ?? 0) > 1 ? 's' : ''} de cette liste.`}
      >
        <div className="space-y-2.5">
          <Button
            className="h-auto w-full whitespace-normal py-3"
            loading={generate.isPending && generate.variables === 'keep'}
            disabled={generate.isPending}
            onClick={() => generate.mutate('keep')}
          >
            Garder mes modifications et régénérer le reste
          </Button>
          <Button
            variant="secondary"
            className="h-auto w-full whitespace-normal py-3 text-danger"
            loading={generate.isPending && generate.variables === 'replace'}
            disabled={generate.isPending}
            onClick={() => generate.mutate('replace')}
          >
            Tout remplacer et perdre mes modifications
          </Button>
          <Button variant="ghost" className="w-full" onClick={closeConflict}>
            Annuler
          </Button>
        </div>
      </Modal>
    </>
  )

  if (!state.configured && !document && items.length === 0) return <NotConfigured />

  if (!document && items.length === 0) {
    return (
      <>
        {notice}
        {active ? null : (
          <EmptyState
            icon={ClipboardList}
            title="Actions & Décisions"
            action={
              <div className="flex flex-col items-center gap-2">
                <Button onClick={() => generate.mutate('ask')} loading={generate.isPending}>
                  <Sparkles className="size-4" />
                  Relever les actions
                </Button>
                <Button
                  variant="ghost"
                  onClick={() => setEditing({ kind: 'action', item: null })}
                >
                  <Plus className="size-4" />
                  Ajouter à la main
                </Button>
              </div>
            }
          >
            Les tâches et les choix arrêtés, avec leur horodatage. Le responsable et l’échéance
            n’apparaissent que s’ils sont dits. Si une voix nommée s’engage elle-même, elle est
            proposée comme responsable.
            <ExternalNotice />
          </EmptyState>
        )}
        {dialogs}
      </>
    )
  }

  const section = (kind: Kind, title: string, list: AiItem[], empty: string, count?: string) => (
    <section>
      <div className="flex items-center justify-between gap-3">
        <h4 className="text-[12px] font-bold uppercase tracking-[0.1em] text-ink-muted">
          {title}{' '}
          {count ? <span className="ml-1 font-medium normal-case tracking-normal">{count}</span> : null}
        </h4>
        <Button variant="ghost" size="sm" onClick={() => setEditing({ kind, item: null })}>
          <Plus className="size-3.5" />
          Ajouter
        </Button>
      </div>
      {list.length === 0 ? (
        <p className="mt-2 text-[13.5px] leading-6 text-ink-muted">{empty}</p>
      ) : (
        <ul className="mt-1 divide-y divide-line">
          {list.map((item) => (
            <li key={item.id} className="flex items-start gap-2.5 py-3">
              {kind === 'action' ? (
                <button
                  type="button"
                  role="checkbox"
                  aria-checked={item.done}
                  aria-label={`${item.done ? 'Fait' : 'À faire'} : ${item.text}`}
                  onClick={() => toggle.mutate(item)}
                  className="-m-2 grid size-9 shrink-0 place-items-center"
                >
                  <span
                    className={cn(
                      'grid size-5 place-items-center rounded-md border transition',
                      item.done
                        ? 'border-success bg-success text-surface'
                        : 'border-line-strong bg-surface hover:border-brand',
                    )}
                  >
                    {item.done ? <Check className="size-3.5" strokeWidth={3} /> : null}
                  </span>
                </button>
              ) : null}
              <div className="min-w-0 flex-1">
                <p
                  className={cn(
                    'break-words text-[14px] leading-6 text-ink',
                    item.done && 'text-ink-muted line-through',
                  )}
                >
                  {item.text}
                </p>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[12px] text-ink-muted">
                  {item.start !== null ? (
                    <TimeButton start={item.start} onJump={onJump} label={item.text} />
                  ) : null}
                  <button
                    type="button"
                    aria-label={`${item.owner ? `Responsable : ${item.owner}. Changer` : 'Attribuer'} : ${item.text}`}
                    onClick={() => setAssigning(item)}
                    className="-my-1 inline-flex min-h-8 min-w-0 items-center gap-1 rounded-lg text-left font-medium text-ink-soft underline decoration-line-strong underline-offset-2 transition hover:text-ink"
                  >
                    <UserRound className="size-3.5 shrink-0" aria-hidden />
                    <span className="min-w-0 break-words">{item.owner ?? 'Attribuer'}</span>
                  </button>
                  {item.due ? (
                    <span className="inline-flex items-center gap-1 font-medium text-ink-soft">
                      <CalendarClock className="size-3.5" aria-label="Échéance" />
                      {item.due}
                    </span>
                  ) : null}
                  {item.modified ? <span>modifié par vous</span> : null}
                </div>
                {item.proposed_owner && item.start !== null ? (
                  <ProposedOwner
                    name={item.proposed_owner}
                    byName={item.proposed_by_name}
                    start={item.start}
                    onJump={onJump}
                    pending={decideOwner.isPending}
                    onDecide={(owner) => decideOwner.mutate({ item, owner })}
                  />
                ) : null}
              </div>
              <div className="flex shrink-0">
                <button
                  type="button"
                  className={iconButtonClasses}
                  aria-label={`Corriger : ${item.text}`}
                  onClick={() => setEditing({ kind, item })}
                >
                  <Pencil className="size-4" />
                </button>
                <button
                  type="button"
                  className={cn(iconButtonClasses, 'hover:text-danger')}
                  aria-label={`Supprimer : ${item.text}`}
                  onClick={() => setRemoving(item)}
                >
                  <Trash2 className="size-4" />
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )

  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3 sm:px-5">
        <h3 className="mr-auto text-[14px] font-bold text-ink">Actions & Décisions</h3>
        <ResultTools transcriptionId={transcriptionId} title={title} state={state} />
        <Button
          variant="secondary"
          size="sm"
          disabled={active || !state.configured}
          loading={generate.isPending && generate.variables === 'ask'}
          onClick={() => generate.mutate('ask')}
        >
          {document ? <RefreshCw className="size-3.5" /> : <Sparkles className="size-3.5" />}
          {document ? 'Régénérer' : 'Relever'}
        </Button>
      </div>
      {notice}
      {document?.outdated && !active ? <OutdatedNotice subject="Cette liste date" /> : null}
      <div className="flex-1 space-y-7 px-4 py-5 sm:px-5">
        {section(
          'action',
          'Actions',
          actions,
          document ? 'Aucune tâche n’est confiée à quelqu’un dans cette vidéo.' : 'Aucune action.',
          actions.length ? `${done} sur ${actions.length} faite${done > 1 ? 's' : ''}` : undefined,
        )}
        {section(
          'decision',
          'Décisions',
          decisions,
          document ? 'Aucun choix arrêté n’a été relevé dans cette vidéo.' : 'Aucune décision.',
        )}
      </div>
      {document ? (
        <ResultFooter
          model={document.model}
          generatedAt={document.generated_at}
          parts={document.parts}
        />
      ) : null}
      {dialogs}
    </>
  )
}
