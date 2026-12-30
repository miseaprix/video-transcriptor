import { Fragment, type ReactNode } from 'react'

import type { AiCitation } from '../../lib/types'
import { TimeButton } from './shared'

type Block = { kind: 'p' | 'h' | 'ul' | 'ol'; lines: string[]; start?: number }

/** Put by the server around what does not come from the transcript. */
const OUTSIDE_RE = /(⟦[^⟧]*⟧)/
const INLINE_RE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[\d+\])/

function parseBlocks(text: string): Block[] {
  const blocks: Block[] = []
  let open: Block | null = null
  const add = (kind: Block['kind'], line: string, join: boolean, start?: number) => {
    if (open && open.kind === kind && join) open.lines.push(line)
    else blocks.push((open = { kind, lines: [line], start }))
  }
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    const bullet = /^[-*•]\s+(.*)/.exec(line)
    const numbered = /^(\d+)[.)]\s+(.*)/.exec(line)
    const heading = /^#{1,6}\s+(.*)/.exec(line)
    if (!line) {
      // A blank line ends a paragraph but not a list.
      if (open && (open as Block).kind === 'p') open = null
    } else if (bullet) add('ul', bullet[1], true)
    else if (numbered) add('ol', numbered[2], true, Number(numbered[1]))
    else if (heading) add('h', heading[1], false)
    else add('p', line, true)
  }
  return blocks
}

/**
 * The little Markdown used by the answers. Only React text nodes are created: HTML written
 * by the model, or copied from the video, is displayed as plain characters.
 */
export function RichText({
  text,
  citations,
  onJump,
}: {
  text: string
  citations: AiCitation[]
  onJump: (seconds: number) => void
}) {
  const inline = (line: string): ReactNode =>
    line.split(OUTSIDE_RE).map((part, index) =>
      part.startsWith('⟦') ? (
        <span key={index} className="rounded bg-warning-soft px-1 py-0.5 [box-decoration-break:clone]">
          <span className="mr-1.5 text-[11px] font-bold text-warning">Hors transcription :</span>
          {marked(part.slice(1, -1), [])}
        </span>
      ) : (
        <Fragment key={index}>{marked(part, citations)}</Fragment>
      ),
    )
  const marked = (line: string, citations: AiCitation[]): ReactNode =>
    line.split(INLINE_RE).map((part, index) => {
      if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
        return (
          <strong key={index} className="font-semibold text-ink">
            {part.slice(2, -2)}
          </strong>
        )
      }
      if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
        return (
          <code key={index} className="rounded bg-surface-muted px-1 py-0.5 font-mono text-[0.9em]">
            {part.slice(1, -1)}
          </code>
        )
      }
      const number = /^\[(\d+)\]$/.exec(part)
      if (number) {
        const citation = citations.find((item) => item.segment === Number(number[1]))
        return citation ? (
          <TimeButton key={index} start={citation.start} onJump={onJump} label={citation.text} />
        ) : null
      }
      return <Fragment key={index}>{part}</Fragment>
    })

  return (
    <div className="space-y-3 break-words text-[14px] leading-[1.7] text-ink-soft">
      {parseBlocks(text).map((block, index) => {
        if (block.kind === 'ul' || block.kind === 'ol') {
          const List = block.kind
          return (
            <List
              key={index}
              // A list cut by sub-items continues with the number written by the model.
              {...(block.kind === 'ol' ? { start: block.start } : {})}
              className={`space-y-1.5 pl-5 ${block.kind === 'ul' ? 'list-disc' : 'list-decimal'}`}
            >
              {block.lines.map((line, position) => (
                <li key={position}>{inline(line)}</li>
              ))}
            </List>
          )
        }
        if (block.kind === 'h') {
          return (
            <p key={index} className="font-display text-[15px] font-bold text-ink">
              {inline(block.lines[0])}
            </p>
          )
        }
        return (
          <p key={index}>
            {block.lines.map((line, position) => (
              <Fragment key={position}>
                {position > 0 ? <br /> : null}
                {inline(line)}
              </Fragment>
            ))}
          </p>
        )
      })}
    </div>
  )
}
