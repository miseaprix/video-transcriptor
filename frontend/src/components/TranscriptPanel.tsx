import { memo, useCallback, useMemo, useState, type MouseEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import {
  Check,
  Copy,
  FileText,
  Languages,
  PencilLine,
  ScanText,
  UserRoundPlus,
  UsersRound,
} from 'lucide-react'

import type {
  AiMode,
  TranscriptSegment,
  TranscriptionDetail,
  VoiceLine,
} from '../lib/types'
import { formatTimestamp, languageName } from '../lib/format'
import { AiPanel } from './ai/AiPanel'
import { Button, buttonClasses } from './Button'
import {
  SeparationDialog,
  SeparationStatus,
  SpeakerDialog,
  SpeakerDot,
  UNKNOWN_SPEAKER,
  VoicesPanel,
  isSeparating,
  useVoices,
  type SpeakerTarget,
} from './Voices'
import { cn, copyText } from '../lib/utils'

type TabKey = 'transcript' | AiMode

const tabs: Array<{ key: TabKey; label: string; shortLabel: string }> = [
  { key: 'transcript', label: 'Transcription', shortLabel: 'Texte' },
  { key: 'summary', label: 'Compte-rendu', shortLabel: 'Résumé' },
  { key: 'actions', label: 'Actions & Décisions', shortLabel: 'Actions' },
  { key: 'chat', label: 'Chat IA', shortLabel: 'Chat' },
]

function SpeakerButton({
  line,
  label,
  onClick,
}: {
  line: VoiceLine
  label: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={`${label}${line.corrected ? ', choisi à la main' : ''}. Changer qui parle`}
      className="-ml-1.5 inline-flex min-h-7 max-w-full items-center gap-1.5 rounded-lg px-1.5 text-[11.5px] font-bold text-ink transition hover:bg-surface-muted"
    >
      <SpeakerDot person={line.person} />
      <span className="truncate">{label}</span>
      {line.corrected ? (
        <span title="Choisi à la main">
          <PencilLine className="size-3 text-ink-muted" aria-hidden />
        </span>
      ) : null}
    </button>
  )
}

const SegmentRow = memo(function SegmentRow({
  segment,
  lines,
  names,
  separated,
  active,
  onSeek,
  onSpeaker,
}: {
  segment: TranscriptSegment
  lines: VoiceLine[] | undefined
  names: Record<number, string>
  separated: boolean
  active: boolean
  onSeek: (seconds: number) => void
  onSpeaker: (target: SpeakerTarget) => void
}) {
  const handleClick = (event: MouseEvent<HTMLDivElement>) => {
    const selection = window.getSelection()?.toString().trim()
    if (selection) return
    const target = event.target as HTMLElement
    if (target.closest('button')) return
    onSeek(segment.start)
  }
  // Without any voice, only the passages the user named show a speaker.
  const named =
    separated || (lines?.some((line) => line.person || line.corrected) ?? false)
  const textClasses = cn(
    'select-text text-[13px] leading-[1.75] tracking-[-0.005em] transition-colors',
    active ? 'text-ink' : 'text-ink-soft',
  )

  return (
    <div
      onClick={handleClick}
      className={cn(
        'group relative grid cursor-pointer grid-cols-[58px_minmax(0,1fr)] gap-3 rounded-xl px-3 py-2.5 transition-colors sm:grid-cols-[64px_minmax(0,1fr)]',
        active
          ? 'bg-brand-soft shadow-[inset_3px_0_0_var(--brand)]'
          : 'hover:bg-surface-soft',
      )}
    >
      <button
        type="button"
        onClick={() => onSeek(segment.start)}
        aria-label={`Aller à ${formatTimestamp(segment.start)}`}
        className={cn(
          'h-6 select-none justify-self-start rounded font-mono text-[11px] font-medium tabular-nums transition-colors',
          active ? 'text-brand-700' : 'text-ink-faint group-hover:text-brand-700',
        )}
      >
        {formatTimestamp(segment.start)}
      </button>
      {named && lines ? (
        <div className="min-w-0 space-y-1.5">
          {lines.map((line) => (
            <div key={line.first}>
              <SpeakerButton
                line={line}
                label={names[line.person] ?? UNKNOWN_SPEAKER}
                onClick={() => onSpeaker({ segment: segment.index, line })}
              />
              <p className={textClasses}>{line.text}</p>
            </div>
          ))}
        </div>
      ) : (
        <div className="flex min-w-0 items-start gap-1">
          <p className={cn(textClasses, 'min-w-0 flex-1')}>{segment.text}</p>
          {lines ? (
            <button
              type="button"
              onClick={() => onSpeaker({ segment: segment.index, line: lines[0] })}
              aria-label={`Nommer la personne qui parle à ${formatTimestamp(segment.start)}`}
              title="Nommer la personne"
              className="grid size-7 shrink-0 place-items-center rounded-lg text-ink-faint transition hover:bg-surface-muted hover:text-ink focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:hover)]:opacity-0"
            >
              <UserRoundPlus className="size-3.5" />
            </button>
          ) : null}
        </div>
      )}
    </div>
  )
})

export function TranscriptPanel({
  transcription,
  currentTime,
  onSeek,
  onJump,
  onPlayExtract,
}: {
  transcription: TranscriptionDetail
  currentTime: number
  onSeek: (seconds: number) => void
  onJump: (seconds: number) => void
  onPlayExtract: (start: number, end: number) => void
}) {
  const voices = useVoices(transcription.id).data
  const [showVoices, setShowVoices] = useState(false)
  const [startOpen, setStartOpen] = useState(false)
  const [speaker, setSpeaker] = useState<SpeakerTarget | null>(null)
  const names = useMemo(
    () => Object.fromEntries((voices?.people ?? []).map((person) => [person.id, person.label])),
    [voices?.people],
  )
  const voicesOpen = showVoices && Boolean(voices?.separated)

  // In the address, so that a reload comes back to the same tab.
  const [search, setSearch] = useSearchParams()
  const activeTab =
    tabs.find((tab) => tab.key === search.get('onglet'))?.key ?? 'transcript'
  const setActiveTab = (key: TabKey) =>
    setSearch(key === 'transcript' ? {} : { onglet: key }, {
      replace: true,
      preventScrollReset: true,
    })
  const [copied, setCopied] = useState(false)

  const activeIndex = useMemo(() => {
    return transcription.segments.findIndex(
      (segment) => currentTime >= segment.start - 0.05 && currentTime < segment.end,
    )
  }, [transcription.segments, currentTime])

  const transcriptText =
    voices?.text ||
    transcription.transcript_text ||
    transcription.segments
      .map((segment) => segment.text)
      .join('\n')

  const handleCopy = useCallback(async () => {
    if (!transcriptText) return
    try {
      await copyText(transcriptText)
      setCopied(true)
      toast.success('Transcription copiée', {
        description: `${transcription.segments.length} segments copiés dans le presse-papiers.`,
      })
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      toast.error('Copie impossible', {
        description: 'Sélectionnez le texte manuellement pour le copier.',
      })
    }
  }, [transcriptText, transcription.segments.length])

  return (
    <section className="surface flex min-w-0 flex-col overflow-hidden lg:min-h-[620px]">
      <div className="border-b border-line px-2.5 pt-2.5 sm:px-3">
        <div
          role="tablist"
          aria-label="Contenu de la transcription"
          className="flex items-center gap-0.5 sm:gap-1"
        >
          {tabs.map((tab) => {
            const selected = activeTab === tab.key
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={selected}
                aria-controls={`panel-${tab.key}`}
                id={`tab-${tab.key}`}
                onClick={() => setActiveTab(tab.key)}
                className={cn(
                  'relative flex min-w-0 flex-1 items-center justify-center gap-1.5 rounded-t-lg px-1 py-3 text-[10.5px] font-semibold transition-colors sm:flex-none sm:justify-start sm:px-3 sm:text-[11.5px]',
                  selected
                    ? 'text-brand-800'
                    : 'text-ink-muted hover:bg-surface-soft hover:text-ink-soft',
                )}
              >
                <span className="sm:hidden">{tab.shortLabel}</span>
                <span className="hidden sm:inline">{tab.label}</span>
                {selected ? (
                  <span className="absolute inset-x-2.5 bottom-0 h-0.5 rounded-full bg-brand" />
                ) : null}
              </button>
            )
          })}
        </div>
      </div>

      {activeTab === 'transcript' ? (
        <div
          role="tabpanel"
          id="panel-transcript"
          aria-labelledby="tab-transcript"
          className="flex min-h-0 flex-1 flex-col"
        >
          <div className="flex flex-col gap-3 border-b border-line px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:px-5">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[10.5px] text-ink-muted">
              <span className="inline-flex items-center gap-1.5 font-medium text-ink-soft">
                <Languages className="size-3.5 text-brand" />
                {languageName(transcription.language_code)}
              </span>
              <span className="hidden size-0.5 rounded-full bg-ink-faint sm:block" />
              <span>
                <strong className="font-semibold text-ink-soft">
                  {transcription.segments.length}
                </strong>{' '}
                segments
              </span>
              {transcription.language_probability ? (
                <>
                  <span className="hidden size-0.5 rounded-full bg-ink-faint sm:block" />
                  <span>
                    confiance {Math.round(transcription.language_probability * 100)} %
                  </span>
                </>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {voices && transcription.segments.length > 0 ? (
                <Button
                  variant={voicesOpen ? 'soft' : 'secondary'}
                  size="sm"
                  className={cn(
                    'text-[11px]',
                    voicesOpen && 'dark:text-ink dark:hover:bg-brand-soft',
                  )}
                  disabled={!voices.separated && isSeparating(voices)}
                  aria-expanded={voices.separated ? voicesOpen : undefined}
                  onClick={() =>
                    voices.separated ? setShowVoices(!voicesOpen) : setStartOpen(true)
                  }
                >
                  <UsersRound className="size-3.5" />
                  {voices.separated ? `Voix (${voices.people.length})` : 'Identifier les voix'}
                </Button>
              ) : null}
              <Button
                variant={copied ? 'soft' : 'secondary'}
                size="sm"
                onClick={() => void handleCopy()}
                className="text-[11px]"
              >
                {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
                {copied ? 'Copié' : 'Copier'}
              </Button>
              {transcription.txt_url ? (
                <a
                  href={transcription.txt_url}
                  className={buttonClasses({ variant: 'secondary', size: 'sm' })}
                  download
                >
                  <FileText className="size-3.5" />
                  TXT
                </a>
              ) : null}
              {transcription.srt_url ? (
                <a
                  href={transcription.srt_url}
                  className={buttonClasses({ variant: 'secondary', size: 'sm' })}
                  download
                >
                  <ScanText className="size-3.5" />
                  SRT
                </a>
              ) : null}
            </div>
          </div>

          {voices ? (
            <SeparationStatus transcriptionId={transcription.id} state={voices} />
          ) : null}

          <div className="flex-1 overflow-y-auto px-2 py-2 sm:px-3 lg:min-h-[360px] lg:max-h-[calc(100vh-360px)]">
            {voicesOpen && voices ? (
              <VoicesPanel
                transcriptionId={transcription.id}
                state={voices}
                onPlay={onPlayExtract}
                onRestart={() => setStartOpen(true)}
              />
            ) : transcription.segments.length > 0 ? (
              <div className="space-y-0.5">
                {transcription.segments.map((segment) => (
                  <SegmentRow
                    key={`${segment.index}-${segment.start}`}
                    segment={segment}
                    lines={voices?.segments[segment.index]}
                    names={names}
                    separated={voices?.separated ?? false}
                    active={segment.index === activeIndex}
                    onSeek={onSeek}
                    onSpeaker={setSpeaker}
                  />
                ))}
                <div className="flex items-center gap-3 px-3 py-6">
                  <span className="h-px flex-1 bg-line" />
                  <span className="inline-flex items-center gap-1.5 text-[9.5px] font-semibold uppercase tracking-[0.12em] text-ink-faint">
                    <Check className="size-3 text-success" />
                    Fin de la transcription
                  </span>
                  <span className="h-px flex-1 bg-line" />
                </div>
              </div>
            ) : (
              <div className="flex min-h-[300px] flex-col items-center justify-center text-center">
                <FileText className="size-6 text-ink-faint" />
                <p className="mt-3 text-[12.5px] font-semibold text-ink-soft">
                  Aucun segment disponible
                </p>
              </div>
            )}
          </div>

          <div className="border-t border-line bg-surface-soft px-4 py-2.5 sm:px-5">
            <p className="text-[10px] leading-5 text-ink-muted">
              Cliquez sur un horodatage pour déplacer la vidéo, sur un nom pour changer qui parle. Le
              texte reste sélectionnable.
            </p>
          </div>
          {startOpen && voices ? (
            <SeparationDialog
              transcriptionId={transcription.id}
              state={voices}
              onClose={() => setStartOpen(false)}
            />
          ) : null}
          {speaker && voices ? (
            <SpeakerDialog
              transcriptionId={transcription.id}
              state={voices}
              target={speaker}
              onClose={() => setSpeaker(null)}
            />
          ) : null}
        </div>
      ) : (
        <div
          role="tabpanel"
          id={`panel-${activeTab}`}
          aria-labelledby={`tab-${activeTab}`}
          className="flex min-h-0 flex-1 flex-col"
        >
          <AiPanel
            mode={activeTab}
            transcriptionId={transcription.id}
            title={transcription.title}
            currentTime={currentTime}
            onJump={onJump}
          />
        </div>
      )}
    </section>
  )
}
