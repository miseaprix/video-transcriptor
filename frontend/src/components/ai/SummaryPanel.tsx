import { useMutation, useQueryClient } from '@tanstack/react-query'
import { FileText, Info, RefreshCw, Sparkles } from 'lucide-react'

import { generateSummary } from '../../lib/api'
import type { AiState, AiSummaryContent } from '../../lib/types'
import { isActive } from '../../hooks/useAiState'
import { Button } from '../Button'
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
  showError,
} from './shared'

const headingClasses = 'text-[12px] font-bold uppercase tracking-[0.1em] text-ink-muted'

function TimedPoints({
  title,
  points,
  onJump,
}: {
  title: string
  points: AiSummaryContent['key_points']
  onJump: (seconds: number) => void
}) {
  if (points.length === 0) return null
  return (
    <section>
      <h4 className={headingClasses}>{title}</h4>
      <ul className="mt-2 space-y-2.5">
        {points.map((point) => (
          <li
            key={`${point.segment}-${point.text}`}
            className="grid grid-cols-[auto_minmax(0,1fr)] gap-3"
          >
            <span className="pt-px">
              <TimeButton start={point.start} onJump={onJump} label={point.text} />
            </span>
            <span>{point.text}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function SummaryPanel({
  transcriptionId,
  title,
  state,
  onJump,
}: {
  transcriptionId: string
  title: string
  state: AiState
  onJump: (seconds: number) => void
}) {
  const queryClient = useQueryClient()
  const generate = useMutation({
    mutationFn: () => generateSummary(transcriptionId),
    onSuccess: (job) =>
      queryClient.setQueryData<AiState>(['ai', transcriptionId], (old) =>
        old ? { ...old, jobs: { ...old.jobs, summary: job } } : old,
      ),
    onError: showError('Génération impossible'),
  })
  const job = state.jobs.summary
  const active = isActive(job)
  const document = state.summary

  if (!state.configured && !document) return <NotConfigured />

  const notice =
    job && active ? (
      <JobProgress transcriptionId={transcriptionId} job={job} />
    ) : job && (job.status === 'failed' || job.status === 'cancelled') ? (
      <JobFailure job={job}>{document ? 'Le compte-rendu précédent est conservé.' : null}</JobFailure>
    ) : null

  if (!document) {
    return (
      <>
        {notice}
        {active ? null : (
          <EmptyState
            icon={FileText}
            title="Compte-rendu"
            action={
              <Button onClick={() => generate.mutate()} loading={generate.isPending}>
                <Sparkles className="size-4" />
                Rédiger le compte-rendu
              </Button>
            }
          >
            Le contexte, les points clés et les réserves avec leur horodatage, une synthèse par thème
            et les personnes mentionnées.
            <ExternalNotice />
          </EmptyState>
        )}
      </>
    )
  }

  const { context, key_points, caveats = [], topics, people } = document.content
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3 sm:px-5">
        <h3 className="mr-auto text-[14px] font-bold text-ink">Compte-rendu</h3>
        <ResultTools transcriptionId={transcriptionId} title={title} state={state} />
        <Button
          variant="secondary"
          size="sm"
          disabled={active || !state.configured}
          loading={generate.isPending}
          onClick={() => generate.mutate()}
        >
          <RefreshCw className="size-3.5" />
          Régénérer
        </Button>
      </div>
      {notice}
      {document.outdated && !active ? <OutdatedNotice subject="Ce compte-rendu date" /> : null}
      <div className="space-y-7 px-4 py-5 text-[14px] leading-[1.7] text-ink-soft sm:px-5">
        <section>
          <h4 className={headingClasses}>Contexte</h4>
          <p className="mt-2">{context}</p>
        </section>

        <TimedPoints title="Points clés" points={key_points} onJump={onJump} />
        <TimedPoints title="Réserves" points={caveats} onJump={onJump} />

        {topics.length > 0 ? (
          <section>
            <h4 className={headingClasses}>Par thème</h4>
            <div className="mt-2 space-y-5">
              {topics.map((topic, index) => (
                <article key={`${index}-${topic.title}`}>
                  <h5 className="font-display text-[15px] font-bold text-ink">{topic.title}</h5>
                  <p className="mt-1">{topic.summary}</p>
                  {topic.references.length > 0 ? (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {topic.references.map((reference) => (
                        <TimeButton
                          key={reference.segment}
                          start={reference.start}
                          onJump={onJump}
                          label={topic.title}
                        />
                      ))}
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          </section>
        ) : null}

        <section>
          <h4 className={headingClasses}>Personnes mentionnées</h4>
          <p className="mt-2 flex gap-2 text-[12.5px] leading-5 text-ink-muted">
            <Info className="mt-0.5 size-3.5 shrink-0" />
            Un nom cité ne prouve pas que la personne participait.
          </p>
          {people.length > 0 ? (
            <ul className="mt-3 space-y-2">
              {people.map((person, index) => (
                <li key={`${index}-${person.name}`}>
                  <strong className="font-semibold text-ink">{person.name}</strong>{' '}
                  <TimeButton start={person.start} onJump={onJump} label={person.name} />
                  <span className="block text-[13px]">{person.mention}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-2">Aucun nom de personne n’a été relevé.</p>
          )}
        </section>
      </div>
      <ResultFooter
        model={document.model}
        generatedAt={document.generated_at}
        parts={document.parts}
      />
    </>
  )
}
