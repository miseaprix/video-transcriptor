import { useEffect, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient, type UseMutationResult } from '@tanstack/react-query'
import {
  AlertCircle,
  Ban,
  Combine,
  Play,
  RotateCcw,
  Split,
  Square,
  TriangleAlert,
  UsersRound,
} from 'lucide-react'

import {
  cancelVoices,
  getVoices,
  linkVoice,
  namePassage,
  nameVoice,
  resetPassage,
  separateVoices,
} from '../lib/api'
import { formatDurationHuman, formatTimestamp } from '../lib/format'
import type { Voice, VoiceLine, VoicePerson, VoicesState } from '../lib/types'
import { cn } from '../lib/utils'
import { Button } from './Button'
import { Modal } from './Modal'
import { errorText, showError } from './ai/shared'

export const UNKNOWN_SPEAKER = 'Intervenant inconnu'
const MAX_NAME = 80

const field =
  'h-10 w-full min-w-0 rounded-xl border border-line bg-surface px-3 text-[13px] font-normal text-ink outline-none transition placeholder:text-ink-faint focus:border-brand'

// The name is always written next to the dot: the colour is never the only clue.
const dots = [
  'bg-indigo-500',
  'bg-emerald-500',
  'bg-amber-500',
  'bg-rose-500',
  'bg-sky-500',
  'bg-fuchsia-500',
  'bg-lime-600',
  'bg-orange-600',
]

export function SpeakerDot({ person }: { person: number }) {
  return (
    <span
      aria-hidden
      className={cn(
        'inline-block size-2 shrink-0 rounded-full',
        person ? dots[(person - 1) % dots.length] : 'bg-ink-faint',
      )}
    />
  )
}

export function isSeparating(state: VoicesState | undefined): boolean {
  return state?.status === 'queued' || state?.status === 'running'
}

export function useVoices(id: string) {
  return useQuery({
    queryKey: ['voices', id],
    queryFn: () => getVoices(id),
    refetchInterval: (query) => (isSeparating(query.state.data) ? 2000 : false),
  })
}

/** Every command answers with the new state: names change everywhere at once. */
function useVoicesCommand<T>(id: string, command: (input: T) => Promise<VoicesState>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (input: T) => {
      // An older answer must not hide the new state.
      await queryClient.cancelQueries({ queryKey: ['voices', id] })
      return command(input)
    },
    onSuccess: (state) => {
      queryClient.setQueryData(['voices', id], state)
      // Proposed owners and « written before » notices follow the names.
      void queryClient.invalidateQueries({ queryKey: ['ai', id] })
    },
    onError: () => queryClient.invalidateQueries({ queryKey: ['voices', id] }),
  })
}

const keyOf = (name: string) => name.trim().replace(/\s+/g, ' ').toLocaleLowerCase('fr')

/** The other person who already has this name, as the server compares them. */
function findOther(people: VoicePerson[], name: string, except: number): VoicePerson | undefined {
  return people.find((person) => person.id !== except && keyOf(person.label) === keyOf(name))
}

function MergeNotice({ name }: { name: string }) {
  return (
    <p role="status" className="flex gap-2 text-[12px] leading-5 text-warning">
      <Combine className="mt-0.5 size-3.5 shrink-0" aria-hidden />
      <span>
        « {name} » existe déjà : les deux voix deviendront la même personne. Vous pourrez les
        séparer dans le panneau des voix.
      </span>
    </p>
  )
}

// ----------------------------------------------------------------------
// Name of a speaker, from the transcript
// ----------------------------------------------------------------------
export interface SpeakerTarget {
  segment: number
  line: VoiceLine
}

export function SpeakerDialog({
  transcriptionId,
  state,
  target,
  onClose,
}: {
  transcriptionId: string
  state: VoicesState
  target: SpeakerTarget
  onClose: () => void
}) {
  const { line, segment } = target
  const { people } = state
  const current = people.find((person) => person.id === line.person)
  const voice = people.find((person) => person.id === line.voice)
  const [name, setName] = useState(current?.named ? current.label : '')
  const [choice, setChoice] = useState<'passage' | 'voice' | null>(null)

  const passage = { segment, first: line.first, last: line.last }
  const typed = keyOf(name)
  const other = findOther(people, name, line.voice)
  const isUnknown = typed === keyOf(UNKNOWN_SPEAKER)
  // Giving a named voice to someone already known is a correction, not a merge of two people.
  const suggested =
    !voice || isUnknown || line.corrected || (voice.named && other) ? 'passage' : 'voice'
  const scope = voice && !isUnknown ? (choice ?? suggested) : 'passage'

  const save = useVoicesCommand(transcriptionId, () =>
    namePassage(transcriptionId, passage, name, scope, Boolean(other)),
  )
  const reset = useVoicesCommand(transcriptionId, () => resetPassage(transcriptionId, passage))
  const unchanged =
    current !== undefined && typed === keyOf(current.label) && (scope === 'passage' || !line.corrected)
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (typed && !unchanged) save.mutate(undefined, { onSuccess: onClose })
  }
  const error = save.error ?? reset.error
  const suggestions = [
    ...people.filter((person) => person.id !== line.person).map((person) => person.label),
    ...(state.separated && line.person ? [UNKNOWN_SPEAKER] : []),
  ]

  return (
    <Modal
      open
      onClose={onClose}
      title="Qui parle ici ?"
      className="max-h-[calc(100dvh-2rem)] overflow-y-auto"
      footer={
        <>
          {line.corrected ? (
            <Button
              variant="secondary"
              className="sm:mr-auto"
              loading={reset.isPending}
              onClick={() => reset.mutate(undefined, { onSuccess: onClose })}
            >
              <RotateCcw className="size-4" />
              {state.separated ? 'Revenir au choix automatique' : 'Retirer ce nom'}
            </Button>
          ) : null}
          <Button
            type="submit"
            form="speaker-form"
            disabled={!typed || unchanged}
            loading={save.isPending}
          >
            Enregistrer
          </Button>
        </>
      }
    >
      <form id="speaker-form" onSubmit={submit} className="space-y-4">
        <p className="line-clamp-2 text-[12.5px] leading-5 text-ink-muted">
          <span className="font-mono text-[11px]">{formatTimestamp(line.start)}</span> ·{' '}
          {line.text}
        </p>
        <label className="block text-[12px] font-semibold text-ink-soft">
          Nom
          <input
            data-autofocus
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={MAX_NAME}
            autoComplete="off"
            placeholder="Choisir ci-dessous ou saisir un nom"
            className={cn(field, 'mt-1.5')}
          />
        </label>
        {suggestions.length ? (
          <div
            role="group"
            aria-label="Personnes déjà connues"
            className="flex max-h-32 flex-wrap gap-1.5 overflow-y-auto p-0.5"
          >
            {suggestions.map((label) => (
              <button
                key={label}
                type="button"
                aria-pressed={keyOf(label) === typed}
                onClick={() => setName(label)}
                className={cn(
                  'max-w-full truncate rounded-full border px-3 py-1.5 text-[12px] font-medium transition',
                  keyOf(label) === typed
                    ? 'border-brand bg-brand-soft text-brand-700 dark:text-ink'
                    : 'border-line text-ink-soft hover:border-line-strong hover:bg-surface-soft',
                )}
              >
                {label}
              </button>
            ))}
          </div>
        ) : null}
        {voice && !isUnknown ? (
          <fieldset className="space-y-1">
            <legend className="text-[12px] font-semibold text-ink-soft">Appliquer à</legend>
            {(
              [
                ['voice', `Tous les passages de cette voix (${voice.label})`],
                ['passage', 'Seulement ce passage'],
              ] as const
            ).map(([value, label]) => (
              <label
                key={value}
                className="flex min-h-9 cursor-pointer items-center gap-2.5 text-[13px] text-ink-soft"
              >
                <input
                  type="radio"
                  name="scope"
                  checked={scope === value}
                  onChange={() => setChoice(value)}
                  className="size-4 shrink-0 accent-brand"
                />
                <span className="min-w-0 break-words">{label}</span>
              </label>
            ))}
          </fieldset>
        ) : null}
        {!state.separated ? (
          <p className="text-[12px] leading-5 text-ink-muted">
            Ce nom reste sur ce passage. Après « Identifier les voix », la voix qui le contient
            recevra ce nom.
          </p>
        ) : null}
        {scope === 'voice' && other ? <MergeNotice name={other.label} /> : null}
        {error ? (
          <p role="alert" className="text-[12.5px] text-danger">
            {errorText(error)}
          </p>
        ) : null}
      </form>
    </Modal>
  )
}

// ----------------------------------------------------------------------
// Separation
// ----------------------------------------------------------------------
export function SeparationDialog({
  transcriptionId,
  state,
  onClose,
}: {
  transcriptionId: string
  state: VoicesState
  onClose: () => void
}) {
  const [people, setPeople] = useState(state.requested ? String(state.requested) : '')
  const start = useVoicesCommand(transcriptionId, () =>
    separateVoices(transcriptionId, people ? Number(people) : null, state.separated),
  )
  return (
    <Modal
      open
      onClose={onClose}
      title="Identifier les voix"
      description="L’application écoute l’enregistrement sur cet appareil et regroupe les passages dits par une même voix. Vous donnez ensuite les noms."
      className="max-h-[calc(100dvh-2rem)] overflow-y-auto"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Fermer
          </Button>
          <Button type="submit" form="separation-form" loading={start.isPending}>
            <UsersRound className="size-4" />
            {state.separated ? 'Relancer' : 'Lancer'}
          </Button>
        </>
      }
    >
      <form
        id="separation-form"
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          start.mutate(undefined, { onSuccess: onClose })
        }}
      >
        <label className="block text-[12px] font-semibold text-ink-soft">
          Combien de personnes parlent, environ ? (facultatif)
          <input
            data-autofocus
            type="number"
            inputMode="numeric"
            min={1}
            max={20}
            step={1}
            value={people}
            onChange={(event) => setPeople(event.target.value)}
            placeholder={`Environ ${state.default_people}`}
            className={cn(field, 'mt-1.5')}
          />
        </label>
        <p className="text-[12px] leading-5 text-ink-muted">
          Le nombre n’est pas détecté : sans réponse, l’application fait comme s’il y avait environ{' '}
          {state.default_people} personnes. Elle cherche exprès deux voix de plus : une même
          personne peut donc apparaître plusieurs fois, et vous la réunirez.
        </p>
        {state.separated ? (
          <p className="flex gap-2 rounded-xl border border-warning-line bg-warning-soft p-3 text-[12px] leading-5 text-ink-soft">
            <TriangleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
            <span>
              Relancer remplace les voix actuelles. Les noms seront redonnés aux voix retrouvées et
              les passages corrigés avec un nom sont gardés, mais un nom peut ne plus correspondre,
              et les réunions de voix sans nom sont perdues. À vérifier ensuite.
            </span>
          </p>
        ) : null}
        {start.isError ? (
          <p role="alert" className="text-[12.5px] text-danger">
            {errorText(start.error)}
          </p>
        ) : null}
      </form>
    </Modal>
  )
}

export function SeparationStatus({
  transcriptionId,
  state,
}: {
  transcriptionId: string
  state: VoicesState
}) {
  const cancel = useVoicesCommand(transcriptionId, () => cancelVoices(transcriptionId))
  if (isSeparating(state)) {
    const label =
      state.status === 'queued'
        ? 'En attente : une autre séparation est en cours'
        : 'Séparation des voix en cours'
    return (
      <div className="border-b border-line bg-surface-soft px-4 py-3 sm:px-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p role="status" className="text-[12.5px] font-semibold text-ink">
            {label}
          </p>
          <Button
            variant="secondary"
            size="sm"
            loading={cancel.isPending}
            onClick={() => cancel.mutate(undefined, { onError: showError('Annulation impossible') })}
          >
            <Square className="size-3 fill-current" />
            Annuler
          </Button>
        </div>
        <div
          role="progressbar"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={state.progress}
          className="mt-2.5 h-1.5 overflow-hidden rounded-full bg-surface-muted"
        >
          <div
            className="h-full rounded-full bg-brand transition-[width]"
            style={{ width: `${Math.max(3, state.progress)}%` }}
          />
        </div>
        <p className="mt-2 text-[11.5px] leading-5 text-ink-muted">
          Quelques minutes pour une longue réunion. Vous pouvez quitter cette page : le traitement
          continue.
        </p>
      </div>
    )
  }
  if (state.status !== 'failed' && state.status !== 'cancelled') return null
  const failed = state.status === 'failed'
  const Icon = failed ? AlertCircle : Ban
  return (
    <p
      role={failed ? 'alert' : 'status'}
      className={cn(
        'flex gap-2 border-b px-4 py-3 text-[12.5px] leading-5 sm:px-5',
        failed
          ? 'border-danger-line bg-danger-soft text-danger'
          : 'border-line bg-surface-soft text-ink-soft',
      )}
    >
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      {failed ? state.error_message : 'Séparation des voix annulée. Rien n’a changé.'}
    </p>
  )
}

// ----------------------------------------------------------------------
// Panel of the voices
// ----------------------------------------------------------------------
function Extracts({
  voice,
  label,
  onPlay,
}: {
  voice: Voice
  label: string
  onPlay: (start: number, end: number) => void
}) {
  return (
    <>
      {voice.extracts.map(([start, end], index) => (
        <button
          key={start}
          type="button"
          onClick={() => onPlay(start, end)}
          aria-label={`Écouter l’extrait ${index + 1} de ${label}, à ${formatTimestamp(start)}`}
          title="Écouter, ou arrêter"
          className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-brand-soft px-2.5 font-mono text-[11px] font-semibold tabular-nums text-brand-700 transition hover:bg-brand hover:text-white dark:text-ink"
        >
          <Play className="size-2.5 fill-current" aria-hidden />
          {formatTimestamp(start)}
        </button>
      ))}
    </>
  )
}

function PersonCard({
  person,
  people,
  rename,
  link,
  onPlay,
}: {
  person: VoicePerson
  people: VoicePerson[]
  rename: UseMutationResult<
    VoicesState,
    Error,
    { person: number; name: string; merge: boolean }
  >
  link: UseMutationResult<VoicesState, Error, { voice: number; person: number | null }>
  onPlay: (start: number, end: number) => void
}) {
  const saved = person.named ? person.label : ''
  const [name, setName] = useState(saved)
  const [same, setSame] = useState('')
  useEffect(() => setName(saved), [saved])
  const other = name.trim() ? findOther(people, name, person.id) : undefined
  const changed = name.trim().replace(/\s+/g, ' ') !== saved
  const first = person.voices.reduce<number | null>(
    (best, { start }) => (start !== null && (best === null || start < best) ? start : best),
    null,
  )
  const busy = rename.isPending || link.isPending

  return (
    <li className="rounded-2xl border border-line p-4">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
        <SpeakerDot person={person.id} />
        <h4 className="min-w-0 break-words text-[14px] font-bold text-ink">{person.label}</h4>
        <span className="text-[11.5px] text-ink-muted">
          {person.voices.length
            ? `${formatDurationHuman(person.seconds)} de parole`
            : 'Nommée à la main, sans voix à elle'}
          {first !== null ? ` · à partir de ${formatTimestamp(first)}` : ''}
        </span>
        {person.short ? (
          <span className="rounded-full bg-warning-soft px-2 py-0.5 text-[10.5px] font-semibold text-warning">
            Voix courte, à vérifier
          </span>
        ) : null}
      </div>

      {person.doubts.length ? (
        <p className="mt-2 flex gap-2 text-[12px] leading-5 text-warning">
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          <span>
            Laissée sans nom : ses passages portaient déjà {person.doubts.length > 1 ? 'les noms' : 'le nom'}{' '}
            {person.doubts.map((label) => `« ${label} »`).join(', ')}. Écoutez les extraits pour
            choisir.
          </span>
        </p>
      ) : null}

      {person.voices.length ? (
        <ul className="mt-3 space-y-2">
          {person.voices.map((voice) => (
            <li key={voice.id} className="flex flex-wrap items-center gap-1.5">
              {person.voices.length > 1 ? (
                <span className="mr-1 text-[11.5px] text-ink-muted">
                  {voice.label}, {formatDurationHuman(voice.seconds)}
                </span>
              ) : null}
              <Extracts voice={voice} label={voice.label} onPlay={onPlay} />
              {voice.linked ? (
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-8 text-[11.5px]"
                  disabled={busy}
                  aria-label={`Séparer ${voice.label} (${formatDurationHuman(voice.seconds)}) de ${person.label}`}
                  onClick={() => link.mutate({ voice: voice.id, person: null })}
                >
                  <Split className="size-3.5" />
                  Séparer
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}

      <form
        className="mt-3 flex gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          if (changed) rename.mutate({ person: person.id, name, merge: Boolean(other) })
        }}
      >
        <input
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={MAX_NAME}
          autoComplete="off"
          placeholder="Nom de cette personne"
          aria-label={`Nom de ${person.label}`}
          className={field}
        />
        <Button type="submit" variant="secondary" size="sm" className="h-10" disabled={!changed || busy}>
          {other ? 'Réunir' : 'Enregistrer'}
        </Button>
      </form>
      {other && changed ? (
        <div className="mt-2">
          <MergeNotice name={other.label} />
        </div>
      ) : null}

      {people.length > 1 ? (
        <form
          className="mt-2 flex gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            if (same) link.mutate({ voice: person.id, person: Number(same) })
          }}
        >
          <select
            value={same}
            onChange={(event) => setSame(event.target.value)}
            aria-label={`${person.label} est la même personne que`}
            className={cn(field, 'text-ink-soft')}
          >
            <option value="">Même personne que…</option>
            {people
              .filter((item) => item.id !== person.id)
              .map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label}
                </option>
              ))}
          </select>
          <Button type="submit" variant="secondary" size="sm" className="h-10" disabled={!same || busy}>
            Réunir
          </Button>
        </form>
      ) : null}
    </li>
  )
}

export function VoicesPanel({
  transcriptionId,
  state,
  onPlay,
  onRestart,
}: {
  transcriptionId: string
  state: VoicesState
  onPlay: (start: number, end: number) => void
  onRestart: () => void
}) {
  const rename = useVoicesCommand(
    transcriptionId,
    (input: { person: number; name: string; merge: boolean }) =>
      nameVoice(transcriptionId, input.person, input.name, input.merge),
  )
  const link = useVoicesCommand(
    transcriptionId,
    (input: { voice: number; person: number | null }) =>
      linkVoice(transcriptionId, input.voice, input.person),
  )
  const error = rename.error ?? link.error
  return (
    <div className="px-4 py-4 sm:px-5">
      <div className="flex items-start justify-between gap-3">
        <p className="min-w-0 flex-1 text-[12px] leading-5 text-ink-muted">
          Écoutez les extraits, donnez un nom, réunissez les voix d’une même personne. Les voix sont
          séparées automatiquement : des erreurs sont possibles, surtout sur les voix courtes.
        </p>
        <Button
          variant="secondary"
          size="sm"
          className="text-[11px]"
          disabled={isSeparating(state)}
          onClick={onRestart}
        >
          <RotateCcw className="size-3.5" />
          Relancer
        </Button>
      </div>
      {error ? (
        <p role="alert" className="mt-3 text-[12.5px] text-danger">
          {errorText(error)}
        </p>
      ) : null}
      <ul className="mt-4 space-y-3">
        {state.people.map((person) => (
          <PersonCard
            key={person.id}
            person={person}
            people={state.people}
            rename={rename}
            link={link}
            onPlay={onPlay}
          />
        ))}
      </ul>
    </div>
  )
}
