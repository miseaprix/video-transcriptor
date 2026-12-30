import type { AiItem, AiState } from './types'

/** What can be copied for a message. */
export type MessagePart = 'summary' | 'actions' | 'all'

export function splitOwners(owner: string | null): string[] {
  return (owner ?? '')
    .split(',')
    .map((name) => name.trim())
    .filter(Boolean)
}

/** A comma separates two people. */
export function ownerName(name: string): string {
  return name.replace(/,/g, ' ').replace(/\s+/g, ' ').trim()
}

const line = (text: string) => text.replace(/\s+/g, ' ').trim()
const list = (title: string, lines: string[]) =>
  lines.length ? [[title, ...lines.map((text) => `• ${text}`)].join('\n')] : []

function itemLine(item: AiItem): string {
  const owner = item.owner || (item.proposed_owner && `${item.proposed_owner} (à confirmer)`)
  const details = [item.text, owner, item.due].filter((text): text is string => Boolean(text))
  return details.map(line).join(' — ') + (item.done ? ' (terminée)' : '')
}

export function availableParts(state: AiState): MessagePart[] {
  const parts: MessagePart[] = []
  if (state.summary) parts.push('summary')
  if (state.items.length) parts.push('actions')
  return parts.length === 2 ? [...parts, 'all'] : parts
}

/** Plain text which stays readable anywhere: titles alone on their line, bullets, no time. */
export function messageText(title: string, state: AiState, part: MessagePart): string {
  const blocks: string[] = [line(title)]
  if (part !== 'actions' && state.summary) {
    const { context, key_points, caveats = [], topics, people } = state.summary.content
    blocks.push(
      `COMPTE-RENDU`,
      `Contexte\n${line(context)}`,
      ...list('Points clés', key_points.map((point) => line(point.text))),
      ...list('Réserves', caveats.map((point) => line(point.text))),
      ...list('Par thème', topics.map((topic) => `${line(topic.title)} : ${line(topic.summary)}`)),
      ...list(
        'Personnes mentionnées (pas forcément présentes)',
        people.map((person) => `${line(person.name)} : ${line(person.mention)}`),
      ),
    )
  }
  if (part !== 'summary') {
    const of = (kind: AiItem['kind']) =>
      state.items.filter((item) => item.kind === kind).map(itemLine)
    blocks.push(...list('ACTIONS', of('action')), ...list('DÉCISIONS', of('decision')))
  }
  return blocks.join('\n\n')
}
