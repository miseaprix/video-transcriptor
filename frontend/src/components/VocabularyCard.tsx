import { useCallback, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BookA, Pencil } from 'lucide-react'
import { toast } from 'sonner'

import { ApiError, getVocabulary, saveVocabulary } from '../lib/api'
import { Button } from './Button'
import { Modal } from './Modal'

const textareaClasses =
  'mt-2 w-full rounded-xl border border-line bg-surface-soft px-3.5 py-2.5 text-[13px] leading-6 text-ink outline-none transition placeholder:text-ink-faint focus:border-brand/50 focus:bg-surface focus:ring-4 focus:ring-brand/10 disabled:opacity-60'
const labelClasses = 'text-[11px] font-bold uppercase tracking-[0.1em] text-ink-muted'

export function VocabularyCard({
  extra,
  onExtraChange,
  disabled,
}: {
  extra: string
  onExtraChange: (value: string) => void
  disabled: boolean
}) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const vocabulary = useQuery({ queryKey: ['vocabulary'], queryFn: getVocabulary })
  const terms = vocabulary.data?.terms ?? []

  const save = useMutation({
    mutationFn: () => saveVocabulary([draft]),
    onSuccess: (saved) => {
      queryClient.setQueryData(['vocabulary'], saved)
      setOpen(false)
      toast.success('Vocabulaire par défaut enregistré')
    },
  })

  const { reset } = save
  // Stable reference: Modal resets the focus whenever onClose changes.
  const close = useCallback(() => {
    setOpen(false)
    reset()
  }, [reset])

  return (
    <section className="surface mt-5 p-5 sm:p-6">
      <div className="flex items-center gap-2.5">
        <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-brand-soft text-brand-700">
          <BookA className="size-[18px]" />
        </span>
        <div>
          <h2 className="text-[15px] font-bold text-ink">Vocabulaire</h2>
          <p className="text-[11.5px] text-ink-muted">
            Noms propres et termes techniques que Whisper risque de mal écrire
          </p>
        </div>
      </div>

      <div className="mt-5 grid gap-5 md:grid-cols-2">
        <div className="min-w-0">
          <div className="flex items-center justify-between gap-3">
            <h3 className={labelClasses}>Liste par défaut</h3>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={!vocabulary.isSuccess}
              onClick={() => {
                setDraft(terms.join('\n'))
                setOpen(true)
              }}
            >
              <Pencil className="size-3.5" />
              Modifier
            </Button>
          </div>
          {vocabulary.isError ? (
            <p className="mt-2 text-[12px] text-danger">La liste n’a pas pu être chargée.</p>
          ) : terms.length > 0 ? (
            <ul className="mt-2 flex max-h-28 flex-wrap gap-1.5 overflow-y-auto">
              {terms.map((term) => (
                <li
                  key={term}
                  className="max-w-full truncate rounded-md border border-line bg-surface-soft px-2 py-1 text-[11.5px] font-medium text-ink-soft"
                >
                  {term}
                </li>
              ))}
            </ul>
          ) : vocabulary.isSuccess ? (
            <p className="mt-2 text-[12px] leading-5 text-ink-muted">
              Aucun terme. Cette liste s’applique à chaque nouvel import.
            </p>
          ) : null}
        </div>

        <div className="min-w-0">
          <label htmlFor="vocabulary-extra" className={labelClasses}>
            En plus, pour cet import
          </label>
          <textarea
            id="vocabulary-extra"
            rows={2}
            value={extra}
            onChange={(event) => onExtraChange(event.target.value)}
            placeholder="Anthropic, Claude Code, CLAUDE.md"
            className={textareaClasses}
            disabled={disabled}
          />
          <p className="mt-1 text-[11px] leading-5 text-ink-muted">
            Séparez les termes par des virgules ou des retours à la ligne.
          </p>
        </div>
      </div>

      <Modal
        open={open}
        onClose={close}
        title="Vocabulaire par défaut"
        description="Un terme par ligne, les plus importants en premier : Whisper ne lit qu’une liste courte. Les transcriptions déjà faites ne changent pas."
        footer={
          <>
            <Button variant="secondary" onClick={close} disabled={save.isPending}>
              Annuler
            </Button>
            <Button onClick={() => save.mutate()} loading={save.isPending}>
              Enregistrer
            </Button>
          </>
        }
      >
        <textarea
          aria-label="Termes du vocabulaire par défaut"
          rows={9}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder={'Anthropic\nClaude Code\nCLAUDE.md'}
          className={textareaClasses}
        />
        {save.isError ? (
          <p role="alert" className="mt-2 text-[12px] text-danger">
            {save.error instanceof ApiError
              ? save.error.message
              : 'Le vocabulaire n’a pas pu être enregistré.'}
          </p>
        ) : null}
      </Modal>
    </section>
  )
}
