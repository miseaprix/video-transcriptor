import { useState, type FormEvent } from 'react'
import { useMutation } from '@tanstack/react-query'

import { updateAiItem } from '../../lib/api'
import { ownerName, splitOwners } from '../../lib/message'
import type { AiItem } from '../../lib/types'
import { Button } from '../Button'
import { Modal } from '../Modal'
import { errorText, fieldClasses } from './shared'

/** One or several people, among the names given to the voices or typed freely. */
export function OwnerDialog({
  transcriptionId,
  item,
  people,
  onClose,
  onSaved,
}: {
  transcriptionId: string
  item: AiItem
  people: string[]
  onClose: () => void
  onSaved: () => void
}) {
  const [chosen, setChosen] = useState(() => splitOwners(item.owner))
  const [typed, setTyped] = useState('')
  // Fixed when the dialog opens: an unticked name stays in the list.
  const [names] = useState(() => [...new Set([...people.map(ownerName), ...chosen])].filter(Boolean))
  const owner = [...new Set([...chosen, ...splitOwners(typed)])].join(', ')
  // A long action must not push the buttons off a small screen.
  const text = item.text.length > 140 ? `${item.text.slice(0, 140)}…` : item.text
  const save = useMutation({
    mutationFn: () => updateAiItem(transcriptionId, item.id, { owner }),
    onSuccess: () => {
      onSaved()
      onClose()
    },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    // Nothing chosen: a proposed owner stays proposed.
    if (owner === splitOwners(item.owner).join(', ')) onClose()
    else save.mutate()
  }

  return (
    <Modal open onClose={onClose} title="Responsables" description={text}>
      <form onSubmit={submit} className="space-y-4">
        {names.length ? (
          <fieldset>
            <legend className="text-[12px] font-semibold text-ink-soft">Personnes nommées</legend>
            <div className="mt-1.5 max-h-[35dvh] overflow-y-auto rounded-xl border border-line">
              {names.map((name, index) => (
                <label
                  key={name}
                  className="flex min-h-11 cursor-pointer items-center gap-3 px-3.5 py-2 text-[14px] text-ink hover:bg-surface-soft"
                >
                  <input
                    type="checkbox"
                    {...(index === 0 ? { 'data-autofocus': true } : {})}
                    checked={chosen.includes(name)}
                    onChange={(event) =>
                      setChosen(
                        event.target.checked
                          ? [...chosen, name]
                          : chosen.filter((other) => other !== name),
                      )
                    }
                    className="size-4 shrink-0 accent-brand"
                  />
                  <span className="min-w-0 break-words">
                    {name}
                    {item.proposed_owner && ownerName(item.proposed_owner) === name ? (
                      <span className="text-ink-muted"> (proposé)</span>
                    ) : null}
                  </span>
                </label>
              ))}
            </div>
          </fieldset>
        ) : null}
        <label className="block text-[12px] font-semibold text-ink-soft">
          {names.length ? 'Autre personne' : 'Nom'}
          <input
            {...(names.length ? {} : { 'data-autofocus': true })}
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            maxLength={200}
            autoComplete="off"
            placeholder="Nom, autre nom"
            className={fieldClasses}
          />
        </label>
        {save.isError ? (
          <p role="alert" className="text-[12.5px] text-danger">
            {owner.length > 200 ? 'Trop de noms : 200 caractères au plus.' : errorText(save.error)}
          </p>
        ) : null}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button type="button" variant="secondary" onClick={onClose}>
            Annuler
          </Button>
          <Button type="submit" loading={save.isPending}>
            Enregistrer
          </Button>
        </div>
      </form>
    </Modal>
  )
}
