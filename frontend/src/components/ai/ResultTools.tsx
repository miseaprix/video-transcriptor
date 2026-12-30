import { useRef, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, Replace, Undo2 } from 'lucide-react'
import { toast } from 'sonner'

import {
  addAiCorrection,
  getVocabulary,
  previewAiCorrection,
  saveVocabulary,
  undoAiCorrection,
} from '../../lib/api'
import { availableParts, messageText, type MessagePart } from '../../lib/message'
import type { AiState } from '../../lib/types'
import { copyText } from '../../lib/utils'
import { useDebouncedValue } from '../../hooks/useDebouncedValue'
import { Button } from '../Button'
import { Modal } from '../Modal'
import { errorText, fieldClasses, showError } from './shared'

const partLabels: Record<MessagePart, string> = {
  summary: 'Compte-rendu',
  actions: 'Actions et décisions',
  all: 'Tout',
}
const clean = (term: string) => term.trim().replace(/\s+/g, ' ')
const times = (count: number) => `${count} remplacement${count > 1 ? 's' : ''}`

function Vocabulary({ term }: { term: string }) {
  const queryClient = useQueryClient()
  const vocabulary = useQuery({ queryKey: ['vocabulary'], queryFn: getVocabulary })
  const add = useMutation({
    mutationFn: async () => {
      const { terms } = await getVocabulary()
      const others = terms.filter((other) => other.toLowerCase() !== term.toLowerCase())
      return saveVocabulary([...others, term])
    },
    onSuccess: (saved) => {
      queryClient.setQueryData(['vocabulary'], saved)
      toast.success(`« ${term} » ajouté au vocabulaire`, {
        description: 'Il servira aux prochaines transcriptions.',
      })
    },
    onError: showError('Ajout au vocabulaire impossible'),
  })
  // The vocabulary splits its terms there.
  if (!vocabulary.data || /[,;]/.test(term)) return null
  if (vocabulary.data.terms.includes(term)) {
    return <span className="text-[12px] text-ink-muted">Déjà dans le vocabulaire</span>
  }
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="h-auto min-h-9 whitespace-normal text-left"
      loading={add.isPending}
      aria-label={`Ajouter « ${term} » au vocabulaire`}
      onClick={() => add.mutate()}
    >
      Ajouter au vocabulaire
    </Button>
  )
}

function CorrectionForm({ transcriptionId, state }: { transcriptionId: string; state: AiState }) {
  const queryClient = useQueryClient()
  const [oldTerm, setOldTerm] = useState('')
  const [newTerm, setNewTerm] = useState('')
  const [message, setMessage] = useState('')
  const first = useRef<HTMLInputElement>(null)
  const { corrections } = state
  const terms = { old: clean(oldTerm), new: clean(newTerm) }
  const settled = useDebouncedValue(JSON.stringify(terms))
  const ready = Boolean(terms.old && terms.new && terms.old !== terms.new)
  const preview = useQuery({
    // The count follows what is shown: another correction or generation changes it.
    queryKey: ['ai-correction', transcriptionId, settled, state.corrections, state.items, state.summary],
    queryFn: () => previewAiCorrection(transcriptionId, JSON.parse(settled)),
    enabled: ready && settled === JSON.stringify(terms),
    retry: false,
    gcTime: 0,
  })
  const found = ready && settled === JSON.stringify(terms) ? preview.data : undefined
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['ai', transcriptionId] })
  const done = (text: string) => {
    setMessage(text)
    first.current?.focus()
    return refresh()
  }

  const apply = useMutation({
    mutationFn: () => addAiCorrection(transcriptionId, terms),
    onSuccess: () => {
      const text = `« ${terms.old} » remplacé par « ${terms.new} » : ${times(found?.count ?? 0)}.`
      setOldTerm('')
      setNewTerm('')
      return done(text)
    },
  })
  const undo = useMutation({
    mutationFn: (correction: AiState['corrections'][number]) =>
      undoAiCorrection(transcriptionId, correction.id),
    onSuccess: (_result, correction) =>
      done(`Correction annulée : « ${correction.old} » est de nouveau affiché.`),
    onError: (error) => {
      showError('Annulation impossible')(error)
      void refresh()
    },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (found?.count && !apply.isPending) apply.mutate()
  }
  const edit = (change: (value: string) => void) => (value: string) => {
    change(value)
    setMessage('')
    apply.reset()
  }
  const error = apply.error ?? (found ? null : preview.error)
  const places = found && [
    [found.places.summary, 'dans le compte-rendu'],
    [found.places.action, 'dans les actions'],
    [found.places.decision, 'dans les décisions'],
  ]

  return (
    <div className="max-h-[65dvh] space-y-4 overflow-y-auto px-1 pb-1 text-[13px] leading-5 text-ink-soft">
      <p>
        Le remplacement vaut pour le compte-rendu, les actions et les décisions, même après une
        régénération. <strong className="font-semibold">La transcription d’origine n’est pas modifiée</strong>,
        ni le chat.
      </p>
      <form onSubmit={submit} className="space-y-4">
        <label className="block text-[12px] font-semibold text-ink-soft">
          Texte à remplacer
          <input
            ref={first}
            data-autofocus
            value={oldTerm}
            onChange={(event) => edit(setOldTerm)(event.target.value)}
            maxLength={80}
            autoComplete="off"
            className={fieldClasses}
          />
        </label>
        <label className="block text-[12px] font-semibold text-ink-soft">
          Nouveau texte
          <input
            value={newTerm}
            onChange={(event) => edit(setNewTerm)(event.target.value)}
            maxLength={80}
            autoComplete="off"
            className={fieldClasses}
          />
        </label>
        <div role="status" className="min-h-5">
          {message ||
            (found
              ? found.count
                ? `${times(found.count)} : ${places!
                    .filter(([count]) => count)
                    .map((place) => place.join(' '))
                    .join(', ')}.`
                : 'Aucun remplacement : ce mot entier n’apparaît pas.'
              : ready && !error
                ? 'Recherche…'
                : 'Mots entiers, majuscules ou non, accents compris.')}
          {!message && found?.others.length ? (
            <span className="mt-1 block text-warning">
              Non compris :{' '}
              {found.others.map(({ term, count }) => `« ${term} » (${count} fois)`).join(', ')}. Si
              besoin, corrigez-le à part.
            </span>
          ) : null}
        </div>
        {error ? (
          <p role="alert" className="text-[12.5px] text-danger">
            {errorText(error)}
          </p>
        ) : null}
        <Button type="submit" className="w-full" loading={apply.isPending} disabled={!found?.count}>
          Remplacer
        </Button>
      </form>
      {corrections.length ? (
        <section>
          <h3 className="text-[12px] font-bold text-ink">Corrections en place</h3>
          <ul className="mt-1 divide-y divide-line">
            {corrections.map((correction) => (
              <li key={correction.id} className="py-2">
                <p className="break-words text-ink">
                  {correction.old} <span aria-label="remplacé par">→</span> {correction.new}
                </p>
                <div className="-ml-3 flex flex-wrap items-center gap-x-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={undo.isPending}
                    aria-label={`Annuler la correction de « ${correction.old} »`}
                    onClick={() => undo.mutate(correction)}
                  >
                    <Undo2 className="size-3.5" />
                    Annuler
                  </Button>
                  <Vocabulary term={correction.new} />
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}

/** Same two commands above the report and the actions: they concern both. */
export function ResultTools({
  transcriptionId,
  title,
  state,
}: {
  transcriptionId: string
  title: string
  state: AiState
}) {
  const [open, setOpen] = useState<'correct' | 'copy' | null>(null)
  const close = () => setOpen(null)
  const available = availableParts(state)
  const copy = async (part: MessagePart) => {
    try {
      await copyText(messageText(title, state, part))
      toast.success(`Copié : ${partLabels[part].toLowerCase()}`, {
        description: 'Collez le texte dans votre message.',
      })
      close()
    } catch {
      toast.error('Copie impossible', {
        description: 'Sélectionnez le texte manuellement pour le copier.',
      })
    }
  }

  return (
    <>
      <Button variant="secondary" size="sm" onClick={() => setOpen('correct')}>
        <Replace className="size-3.5" />
        Corriger un terme
      </Button>
      <Button
        variant="secondary"
        size="sm"
        disabled={!available.length}
        onClick={() => setOpen('copy')}
      >
        <Copy className="size-3.5" />
        Copier
      </Button>
      <Modal open={open === 'correct'} onClose={close} title="Corriger un terme">
        <CorrectionForm transcriptionId={transcriptionId} state={state} />
      </Modal>
      <Modal
        open={open === 'copy'}
        onClose={close}
        title="Copier pour un message"
        description="Le texte va seulement dans votre presse-papiers. Rien n’est envoyé."
      >
        <div className="space-y-2.5">
          {(Object.keys(partLabels) as MessagePart[]).map((part, index) => (
            <Button
              key={part}
              variant="secondary"
              className="w-full"
              disabled={!available.includes(part)}
              {...(available[0] === part || (!available.length && !index)
                ? { 'data-autofocus': true }
                : {})}
              onClick={() => void copy(part)}
            >
              {partLabels[part]}
            </Button>
          ))}
        </div>
      </Modal>
    </>
  )
}
