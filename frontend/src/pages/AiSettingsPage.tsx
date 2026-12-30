import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  Copy,
  KeyRound,
  Pencil,
  PlugZap,
  Plus,
  RefreshCw,
  Server,
  SlidersHorizontal,
  Trash2,
} from 'lucide-react'
import { toast } from 'sonner'

import {
  ApiError,
  activateAiProfile,
  assignAiMode,
  deleteAiProfile,
  duplicateAiProfile,
  getAiSettings,
  listAiModels,
  saveAiProfile,
  testAiConnection,
} from '../lib/api'
import type {
  AiConnectionInput,
  AiLocality,
  AiMode,
  AiModeChoice,
  AiModel,
  AiModelList,
  AiProfile,
  AiProvider,
  AiSettings,
  AiTestResult,
} from '../lib/types'
import { Button } from '../components/Button'
import { Modal } from '../components/Modal'
import { cn } from '../lib/utils'

const fieldClasses =
  'mt-1.5 h-11 w-full min-w-0 rounded-xl border border-line bg-surface-soft px-3.5 text-[14px] text-ink outline-none transition placeholder:text-ink-faint focus:border-brand/50 focus:bg-surface focus:ring-4 focus:ring-brand/10 disabled:opacity-60 sm:text-[13px]'
const labelClasses = 'text-[12px] font-semibold text-ink-soft'
const helpClasses = 'mt-1.5 text-[11.5px] leading-5 text-ink-muted'
const DEFAULT_CONTEXT = 16_384
const MIN_CONTEXT = 4_096
const MAX_CONTEXT = 1_048_576
/** Pause in typing after which the server is asked for its models. */
const TYPING_PAUSE_MS = 800

const modeLabels: Record<AiMode, string> = {
  summary: 'Compte-rendu',
  actions: 'Actions & Décisions',
  chat: 'Chat IA',
}
/** What the task asks of a model. No ranking of models: none was measured. */
const modeNeeds: Record<AiMode, string> = {
  summary:
    'Lire toute la transcription et en tirer une synthèse fidèle : demande un grand contexte et de la rigueur.',
  actions:
    'Repérer qui fait quoi et pour quand, sans rien inventer : demande de la précision et le respect d’un format strict.',
  chat: 'Répondre à vos questions une par une en citant les passages : demande surtout de la rapidité.',
}
const followActive: AiModeChoice = {
  profile: null,
  model: null,
  context_tokens: null,
  own_sources: false,
}
const modes = Object.keys(modeLabels) as AiMode[]

const localityLabels: Record<AiLocality, string> = {
  machine: 'Sur cette machine',
  network: 'Réseau privé',
  external: 'Hors de votre réseau',
  unknown: 'Emplacement non vérifié',
}

interface Draft {
  name: string
  provider: AiProvider
  baseUrl: string
  model: string
  /** Empty until a model gives it, or the user. */
  context: string
  keepAlive: number
  apiKey: string
  clearKey: boolean
}

function originOf(url: string): string | null {
  try {
    return new URL(url.trim()).origin
  } catch {
    return null
  }
}

function draftFrom(saved: AiProfile | null): Draft {
  return {
    name: saved?.name ?? '',
    provider: saved?.provider ?? 'ollama',
    baseUrl: saved?.base_url ?? '',
    model: saved?.model ?? '',
    context: String(saved?.context_tokens ?? ''),
    keepAlive: saved?.keep_alive_seconds ?? 60,
    apiKey: '',
    clearKey: false,
  }
}

function connectionInput(draft: Draft): AiConnectionInput {
  return {
    provider: draft.provider,
    base_url: draft.baseUrl,
    model: draft.model,
    context_tokens: Number(draft.context) || DEFAULT_CONTEXT,
    ...(draft.apiKey.trim() ? { api_key: draft.apiKey } : {}),
    clear_api_key: draft.clearKey,
  }
}

function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Une erreur inattendue est survenue.'
}

function needsConfirmation(error: unknown): error is ApiError {
  return error instanceof ApiError && error.code === 'ai_external_confirmation'
}

type ModelsState =
  | { step: 'waiting' }
  | { step: 'loading' }
  | { step: 'failed'; message: string }
  | { step: 'ready'; list: AiModelList }

/** Ollama accepts a name without its tag: "gemma4" is "gemma4:latest". */
function findModel(list: AiModelList | undefined, name: string): AiModel | undefined {
  return list?.models.find((model) => model.name === name || model.name === `${name}:latest`)
}

function ModelField({
  value,
  state,
  onPick,
  onType,
  onRefresh,
}: {
  value: string
  state: ModelsState
  onPick: (model: AiModel) => void
  onType: (name: string) => void
  onRefresh: () => void
}) {
  const id = useId()
  const list = state.step === 'ready' ? state.list : undefined
  const known = findModel(list, value)
  const typed = list?.listed === false
  const message = {
    waiting: 'La liste apparaît dès que l’adresse du serveur est remplie.',
    loading: 'Recherche des modèles sur le serveur…',
    failed: state.step === 'failed' ? state.message : '',
    ready: typed
      ? 'Ce service ne fournit pas la liste de ses modèles : saisissez le nom exact.'
      : !list?.models.length
        ? 'Aucun modèle capable de discuter n’est installé sur ce serveur.'
        : value && !known
          ? `« ${value} » n’est pas sur ce serveur : choisissez un autre modèle.`
          : '',
  }[state.step]
  const problem = state.step === 'failed' || (state.step === 'ready' && !typed)

  return (
    <div className="min-w-0">
      <div className="flex min-h-5 items-center justify-between gap-2">
        <label htmlFor={id} className={labelClasses}>
          Modèle
        </label>
        <button
          type="button"
          onClick={onRefresh}
          disabled={state.step === 'waiting' || state.step === 'loading'}
          className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold text-brand-700 hover:text-brand-800 disabled:opacity-50 dark:text-brand-200"
        >
          <RefreshCw className={cn('size-3.5', state.step === 'loading' && 'animate-spin')} />
          Actualiser la liste
        </button>
      </div>
      {typed ? (
        <input
          id={id}
          value={value}
          onChange={(event) => onType(event.target.value)}
          className={fieldClasses}
          placeholder="nom-du-modele"
          aria-describedby={`${id}-state`}
          autoCapitalize="off"
          autoCorrect="off"
          spellCheck={false}
          maxLength={255}
          required
        />
      ) : (
        <select
          id={id}
          value={known?.name ?? value}
          onChange={(event) => {
            const model = findModel(list, event.target.value)
            if (model) onPick(model)
          }}
          className={fieldClasses}
          aria-describedby={`${id}-state`}
          disabled={!list?.models.length}
          required
        >
          <option value="" disabled>
            {state.step === 'loading' ? 'Recherche…' : 'Choisir un modèle…'}
          </option>
          {value && !known ? <option value={value}>{value}</option> : null}
          {list?.models.map((model) => (
            <option key={model.name} value={model.name}>
              {model.name}
            </option>
          ))}
        </select>
      )}
      <p
        id={`${id}-state`}
        role="status"
        className={cn(message && helpClasses, message && problem && 'text-warning')}
      >
        {message}
      </p>
    </div>
  )
}

const tokens = (value: number) => `${value.toLocaleString('fr-FR')} jetons`

const maximumOf = (model: AiModel | undefined) =>
  Math.min(model?.max_context ?? MAX_CONTEXT, MAX_CONTEXT)

function contextProblem(value: string, model: AiModel | undefined): string | null {
  const maximum = maximumOf(model)
  if (!value) {
    return 'Ce service n’annonce pas la limite du modèle : choisissez selon sa documentation.'
  }
  if (maximum < MIN_CONTEXT) {
    return `Ce modèle lit au plus ${tokens(maximum)} : trop peu pour une transcription.`
  }
  if (Number(value) > maximum) return `Ce modèle lit au plus ${tokens(maximum)}.`
  return Number(value) < MIN_CONTEXT ? `Choisissez au moins ${tokens(MIN_CONTEXT)}.` : null
}

const CONTEXT_SIZES = [8_192, 16_384, 32_768, 65_536, 131_072]

/**
 * What a size changes. The report and the actions read parts of 6,000 tokens at most: from
 * 16,384 on, only the chat reads more at once.
 */
function contextEffect(size: number, ollama: boolean): string {
  if (size < 16_384) return ollama ? 'plus de découpage, moins de mémoire' : 'plus de découpage'
  if (size < 32_768) return 'peu de découpage'
  return ollama ? 'chat : plus de texte d’un coup, plus de mémoire' : 'chat : plus de texte d’un coup'
}

/** Sizes the model can read, with the advised one, the saved one and the current one. */
function contextSizes(
  model: AiModel | undefined,
  saved: number | undefined,
  value: number,
): number[] {
  const maximum = maximumOf(model)
  const sizes = [...CONTEXT_SIZES, model?.suggested_context ?? 0, saved ?? 0].filter(
    (size) => size >= MIN_CONTEXT && size <= maximum,
  )
  // Never hidden, even when it has to be corrected.
  if (value) sizes.push(value)
  return [...new Set(sizes)].sort((a, b) => a - b)
}

function ContextField({
  value,
  saved,
  model,
  ollama,
  problem,
  onChange,
}: {
  value: string
  /** Size already saved for this model: it stays in the list. */
  saved: number | undefined
  model: AiModel | undefined
  ollama: boolean
  problem: string | null
  onChange: (value: string) => void
}) {
  const id = useId()
  const suggested = model?.suggested_context ?? null
  return (
    <div className="min-w-0">
      <label htmlFor={id} className={labelClasses}>
        Taille de contexte
      </label>
      <select
        id={id}
        // A size the model cannot read stays visible, but is not saved.
        ref={(element) => element?.setCustomValidity(value && problem ? problem : '')}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className={fieldClasses}
        aria-invalid={problem !== null}
        aria-describedby={`${id}-help`}
        required
      >
        <option value="" disabled>
          Choisir une taille…
        </option>
        {contextSizes(model, saved, Number(value)).map((size) => (
          <option key={size} value={size}>
            {[
              tokens(size),
              size === suggested ? 'conseillé' : size === saved ? 'enregistré' : '',
              size > maximumOf(model) ? 'trop grand pour ce modèle' : contextEffect(size, ollama),
            ]
              .filter(Boolean)
              .join(' · ')}
          </option>
        ))}
      </select>
      <div id={`${id}-help`}>
        {problem ? (
          <p role="alert" className="mt-1.5 text-[11.5px] leading-5 text-danger">
            {problem}
          </p>
        ) : null}
        {/* The closed list cuts the end of the choice on a phone. */}
        {value && !problem ? (
          <p className="mt-1.5 text-[11.5px] font-semibold leading-5 text-ink-soft">
            Effet : {contextEffect(Number(value), ollama)}.
          </p>
        ) : null}
        <p className={helpClasses}>
          {model?.max_context ? `Maximum du modèle : ${tokens(model.max_context)}. ` : ''}
          {ollama
            ? 'Texte que le modèle peut lire en une fois.'
            : 'Limite réelle du service : l’application ne peut pas la fixer à distance.'}{' '}
          Le compte-rendu et les actions lisent de toute façon une longue vidéo par parties ;
          au-delà de 16 384, seul le chat y gagne.
        </p>
      </div>
    </div>
  )
}

/** Context size and GPU release: right by default, still within reach. */
function AdvancedFields({
  draft,
  saved,
  model,
  onChange,
}: {
  draft: Draft
  saved: number | undefined
  model: AiModel | undefined
  onChange: (changes: Partial<Draft>) => void
}) {
  const id = useId()
  const [open, setOpen] = useState(false)
  const ollama = draft.provider === 'ollama'
  const problem = contextProblem(draft.context, model)
  // A value to correct is never hidden: the browser could not point at it.
  const shown = open || (Boolean(draft.model) && problem !== null)

  return (
    <div className="rounded-2xl border border-line">
      <button
        type="button"
        aria-expanded={shown}
        aria-controls={`${id}-panel`}
        onClick={() => setOpen(!shown)}
        className="flex min-h-11 w-full items-center justify-between gap-3 rounded-2xl px-4 py-2.5 text-left outline-none transition hover:bg-surface-soft focus-visible:ring-4 focus-visible:ring-brand/20"
      >
        <span className="min-w-0">
          <span className={cn(labelClasses, 'block')}>Réglages avancés</span>
          <span className="block text-[11.5px] leading-5 text-ink-muted">
            Taille de contexte{draft.context ? ` : ${tokens(Number(draft.context))}` : ', selon le modèle'}
          </span>
        </span>
        <ChevronDown
          className={cn('size-4 shrink-0 text-ink-muted transition', shown && 'rotate-180')}
        />
      </button>
      {shown ? (
        <div id={`${id}-panel`} className="grid gap-5 px-4 pb-4 pt-2 sm:grid-cols-2">
          <ContextField
            value={draft.context}
            saved={saved}
            model={model}
            ollama={ollama}
            problem={draft.model ? problem : null}
            onChange={(value) => onChange({ context: value })}
          />
          {ollama ? (
            <div className="min-w-0">
              <label htmlFor={`${id}-keep`} className={labelClasses}>
                Libérer la mémoire graphique
              </label>
              <select
                id={`${id}-keep`}
                value={draft.keepAlive}
                onChange={(event) => onChange({ keepAlive: Number(event.target.value) })}
                className={fieldClasses}
              >
                <option value={0}>Immédiatement après usage</option>
                <option value={60}>Au bout d’une minute</option>
                <option value={300}>Au bout de cinq minutes</option>
              </select>
              <p className={helpClasses}>
                « Immédiatement » libère la carte au plus vite, mais le modèle est rechargé à chaque
                question du chat.
              </p>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

function LocalityNote({ result }: { result: AiTestResult }) {
  if (result.locality === 'external') {
    return (
      <p className="flex gap-2 text-warning">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" />
        <span>
          {result.host} est hors de votre réseau : le texte des transcriptions lui sera envoyé.
        </span>
      </p>
    )
  }
  return (
    <p>
      {result.locality === 'machine'
        ? 'Le service est sur la même machine que l’application.'
        : 'Le service est sur votre réseau privé.'}
    </p>
  )
}

function TestResult({
  result,
  error,
}: {
  result?: AiTestResult
  error: unknown
}) {
  return (
    <div aria-live="polite">
      {result ? (
        <div className="mt-3 space-y-1.5 rounded-xl border border-success-line bg-success-soft p-3 text-[12.5px] leading-5 text-ink-soft">
          <p className="flex gap-2 font-semibold text-ink">
            <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" />
            {result.message}
          </p>
          <LocalityNote result={result} />
          {result.warnings.map((warning) => (
            <p key={warning} className="flex gap-2 text-warning">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" />
              <span>{warning}</span>
            </p>
          ))}
        </div>
      ) : null}
      {error ? (
        <p className="mt-3 flex gap-2 rounded-xl border border-danger-line bg-danger-soft p-3 text-[12.5px] leading-5 text-danger">
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          {errorMessage(error)}
        </p>
      ) : null}
    </div>
  )
}

function ConnectionFields({
  profile,
  draft,
  onChange,
}: {
  profile: AiProfile | null
  draft: Draft
  onChange: (draft: Draft) => void
}) {
  const formId = useId()
  const urlId = useId()
  const keyId = useId()
  const origin = originOf(draft.baseUrl)
  // Origin for which the server holds a key, or null.
  const savedOrigin = profile?.key_saved ? originOf(profile.base_url) : null
  const keySaved = savedOrigin !== null && savedOrigin === origin && !draft.clearKey
  const keyLost = savedOrigin !== null && origin !== null && savedOrigin !== origin

  // ---- Models of the server, asked as soon as the address and the key are typed ----
  const usable = origin !== null && /^https?:\/\/./i.test(origin)
  const target = JSON.stringify([draft.provider, draft.baseUrl.trim(), draft.apiKey, draft.clearKey])
  const [inUrl, setInUrl] = useState(false)
  const [asked, setAsked] = useState({ target: '', version: 0, input: connectionInput(draft) })
  const models = useQuery({
    // A number instead of the request: the key does not belong in a cache.
    queryKey: ['ai-models', formId, asked.version],
    queryFn: ({ signal }) => listAiModels(profile?.id ?? null, asked.input, signal),
    enabled: asked.version > 0,
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  const search = (again = false) => {
    if (!usable || (!again && asked.target === target)) return
    const input = { ...connectionInput(draft), model: '', context_tokens: DEFAULT_CONTEXT }
    setAsked({ target, version: asked.version + 1, input })
  }
  // A typed key must not reach the host of a half-typed address: wait for the end of the field.
  const unfinished = inUrl && draft.apiKey !== ''
  useEffect(() => {
    if (unfinished) return
    const first = asked.version === 0 && profile !== null
    const timer = window.setTimeout(search, first ? 0 : TYPING_PAUSE_MS)
    return () => window.clearTimeout(timer)
  }, [target, unfinished])

  const state: ModelsState =
    !usable || asked.target !== target
      ? { step: 'waiting' }
      : models.isFetching
        ? { step: 'loading' }
        : models.data
          ? { step: 'ready', list: models.data }
          : { step: 'failed', message: errorMessage(models.error) }
  const known = state.step === 'ready' ? findModel(state.list, draft.model) : undefined

  const test = useMutation({
    mutationFn: (input: AiConnectionInput) => testAiConnection(profile?.id ?? null, input),
  })

  function change(changes: Partial<Draft>) {
    test.reset()
    onChange({ ...draft, ...changes })
  }

  /** Another model has other limits: the context size is computed again. */
  function pickModel(model: AiModel) {
    change({ model: model.name, context: String(model.suggested_context ?? '') })
  }

  function changeProvider(provider: AiProvider) {
    const { model, context } = draftFrom(profile?.provider === provider ? profile : null)
    change({ provider, model, context })
  }

  return (
    <div className="space-y-5">
      <fieldset>
        <legend className={labelClasses}>Type de service</legend>
        <div className="mt-1.5 grid grid-cols-2 gap-2">
          {(
            [
              ['ollama', 'Ollama'],
              ['openai', 'Compatible OpenAI'],
            ] as const
          ).map(([value, label]) => (
            <label
              key={value}
              className={cn(
                'flex h-11 cursor-pointer items-center justify-center rounded-xl border px-2 text-center text-[12.5px] font-semibold transition focus-within:ring-4 focus-within:ring-brand/20',
                draft.provider === value
                  ? 'border-brand bg-brand-soft text-brand-800'
                  : 'border-line bg-surface text-ink-soft hover:bg-surface-soft',
              )}
            >
              <input
                type="radio"
                name="provider"
                className="sr-only"
                checked={draft.provider === value}
                onChange={() => changeProvider(value)}
              />
              {label}
            </label>
          ))}
        </div>
      </fieldset>

      <div>
        <label htmlFor={urlId} className={labelClasses}>
          Adresse du serveur
        </label>
        <input
          id={urlId}
          type="url"
          value={draft.baseUrl}
          onFocus={() => setInUrl(true)}
          onBlur={() => {
            setInUrl(false)
            search()
          }}
          onChange={(event) => change({ baseUrl: event.target.value })}
          className={fieldClasses}
          placeholder={
            draft.provider === 'ollama' ? 'http://adresse-du-serveur:11434' : 'https://…/v1'
          }
          autoCapitalize="off"
          autoCorrect="off"
          spellCheck={false}
          required
        />
        <p className={helpClasses}>
          L’adresse est appelée par le serveur de l’application, pas par votre navigateur.
        </p>
      </div>

      <div>
        <label htmlFor={keyId} className={labelClasses}>
          Clé API <span className="font-normal text-ink-muted">(facultative)</span>
        </label>
        <input
          id={keyId}
          type="password"
          value={draft.apiKey}
          onBlur={() => search()}
          onChange={(event) => change({ apiKey: event.target.value, clearKey: false })}
          className={fieldClasses}
          placeholder={keySaved ? 'Saisir une clé pour la remplacer' : 'Aucune clé'}
          aria-describedby={`${keyId}-help`}
          autoComplete="new-password"
        />
        <p id={`${keyId}-help`} className={helpClasses}>
          À remplir si le serveur en demande une. Elle reste sur le serveur de l’application et
          n’est envoyée qu’à cette adresse.
        </p>
        {keySaved ? (
          <div className="mt-1.5 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[11.5px] text-ink-muted">
            <span className="inline-flex items-center gap-1.5 font-medium text-success">
              <KeyRound className="size-3.5" />
              Clé enregistrée
            </span>
            <button
              type="button"
              onClick={() => change({ clearKey: true, apiKey: '' })}
              className="font-semibold text-danger hover:underline"
            >
              Supprimer la clé
            </button>
          </div>
        ) : draft.clearKey ? (
          <p className={helpClasses}>La clé sera supprimée à l’enregistrement.</p>
        ) : keyLost ? (
          <p className="mt-1.5 text-[11.5px] leading-5 text-warning" role="status">
            L’adresse a changé : la clé enregistrée n’est pas envoyée au nouveau serveur.
            Saisissez-la de nouveau si besoin.
          </p>
        ) : null}
      </div>

      <ModelField
        value={draft.model}
        state={state}
        onPick={pickModel}
        onType={(model) => change({ model })}
        onRefresh={() => search(true)}
      />

      <AdvancedFields
        draft={draft}
        saved={draft.model === profile?.model ? profile.context_tokens : undefined}
        model={known}
        onChange={change}
      />

      <div>
        <Button
          type="button"
          variant="secondary"
          className="w-full sm:w-auto"
          disabled={!draft.baseUrl.trim()}
          loading={test.isPending}
          onClick={() => test.mutate(connectionInput(draft))}
        >
          {test.isPending ? null : <PlugZap className="size-4" />}
          Tester la connexion
        </Button>
        <TestResult result={test.data} error={test.error} />
      </div>
    </div>
  )
}

function SectionTitle({
  icon: Icon,
  title,
  description,
}: {
  icon: typeof Server
  title: string
  description: string
}) {
  return (
    <div className="flex items-center gap-2.5">
      <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-brand-soft text-brand-700">
        <Icon className="size-[18px]" />
      </span>
      <div>
        <h2 className="text-[15px] font-bold text-ink">{title}</h2>
        <p className="text-[12px] text-ink-muted">{description}</p>
      </div>
    </div>
  )
}

/** Asked before any text can leave the private network. */
function ExternalModal({
  error,
  action,
  loading,
  onAccept,
  onClose,
}: {
  error: unknown
  action: string
  loading: boolean
  onAccept: () => void
  onClose: () => void
}) {
  return (
    <Modal
      open={needsConfirmation(error)}
      onClose={onClose}
      tone="danger"
      title="Envoyer le texte hors de chez vous ?"
      description={needsConfirmation(error) ? error.message : undefined}
      footer={
        <>
          <Button type="button" variant="secondary" onClick={onClose}>
            Annuler
          </Button>
          <Button type="button" variant="danger" loading={loading} onClick={onAccept}>
            {action}
          </Button>
        </>
      }
    >
      <p className="text-[13px] leading-6 text-ink-soft">
        Les vidéos et l’audio ne sont jamais envoyés. Dès que ce paramétrage est utilisé,
        l’application n’est plus « 100 % locale » : un compte-rendu, une extraction d’actions ou un
        chat envoie le texte à ce service.
      </p>
    </Modal>
  )
}

function ProfileForm({
  profile,
  first,
  onSaved,
  onCancel,
}: {
  profile: AiProfile | null
  first: boolean
  onSaved: (saved: AiSettings) => void
  onCancel: () => void
}) {
  const id = useId()
  const nameRef = useRef<HTMLInputElement>(null)
  const [draft, setDraft] = useState(() => draftFrom(profile))

  useEffect(() => {
    // The very first form is shown with the page: it must not steal the focus.
    if (!first) nameRef.current?.focus()
  }, [])

  const save = useMutation({
    mutationFn: (confirmed: boolean) =>
      saveAiProfile(profile?.id ?? null, {
        ...connectionInput(draft),
        name: draft.name,
        keep_alive_seconds: draft.keepAlive,
        confirm_external: confirmed,
      }),
    onSuccess: (saved) => {
      toast.success(profile ? 'Paramétrage enregistré' : 'Paramétrage créé', {
        description:
          [
            saved.key_dropped ? 'L’adresse a changé : l’ancienne clé API a été effacée.' : '',
            saved.modes_reset.length
              ? `Réglage par mode à revoir (${saved.modes_reset.map((mode) => modeLabels[mode]).join(', ')}) : il reprend le modèle de ce paramétrage, sans sources externes.`
              : '',
          ]
            .filter(Boolean)
            .join(' ') || undefined,
      })
      onSaved(saved)
    },
  })

  const submit = (event: FormEvent) => {
    event.preventDefault()
    save.mutate(false)
  }

  return (
    <form
      onSubmit={submit}
      aria-label={profile ? `Modifier « ${profile.name} »` : 'Nouveau paramétrage'}
      className="space-y-5"
    >
      <div>
        <label htmlFor={`${id}-name`} className={labelClasses}>
          Nom du paramétrage
        </label>
        <input
          ref={nameRef}
          id={`${id}-name`}
          value={draft.name}
          onChange={(event) => setDraft({ ...draft, name: event.target.value })}
          className={fieldClasses}
          placeholder="Ollama de la maison"
          maxLength={80}
          autoComplete="off"
          required
        />
      </div>
      <ConnectionFields profile={profile} draft={draft} onChange={setDraft} />
      {save.isError && !needsConfirmation(save.error) ? (
        <p
          role="alert"
          className="flex gap-2 rounded-xl border border-danger-line bg-danger-soft p-3 text-[12.5px] leading-5 text-danger"
        >
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          {errorMessage(save.error)}
        </p>
      ) : null}

      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        {first ? null : (
          <Button type="button" variant="secondary" onClick={onCancel}>
            Annuler
          </Button>
        )}
        <Button type="submit" loading={save.isPending}>
          Enregistrer
        </Button>
      </div>
      <ExternalModal
        error={save.error}
        action="Accepter et enregistrer"
        loading={save.isPending}
        onAccept={() => save.mutate(true)}
        onClose={() => save.reset()}
      />
    </form>
  )
}

function ProfileRow({
  profile,
  active,
  modesUsing,
  busy,
  activating,
  onActivate,
  onEdit,
  onDuplicate,
  onDelete,
}: {
  profile: AiProfile
  active: boolean
  modesUsing: AiMode[]
  busy: boolean
  activating: boolean
  onActivate: () => void
  onEdit: () => void
  onDuplicate: () => void
  onDelete: () => void
}) {
  const test = useMutation({
    mutationFn: () => testAiConnection(profile.id, connectionInput(draftFrom(profile))),
  })
  const outside = profile.locality === 'external' || profile.locality === 'unknown'
  const actions = [
    { label: 'Modifier', icon: Pencil, onClick: onEdit },
    { label: 'Dupliquer', icon: Copy, onClick: onDuplicate },
    { label: 'Supprimer', icon: Trash2, onClick: onDelete },
  ]
  return (
    <>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-words text-[14.5px] font-bold text-ink">{profile.name}</h3>
          <p className="mt-1 break-words text-[12.5px] leading-5 text-ink-soft">
            {profile.model} · {profile.host}
          </p>
          <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] leading-5 text-ink-muted">
            <span>{profile.provider === 'ollama' ? 'Ollama' : 'Compatible OpenAI'}</span>
            <span>{profile.context_tokens.toLocaleString('fr-FR')} jetons</span>
            <span
              className={cn(
                'inline-flex items-center gap-1.5',
                outside && 'font-semibold text-warning',
              )}
            >
              {outside ? <AlertTriangle className="size-3.5" /> : null}
              {localityLabels[profile.locality]}
            </span>
            {profile.key_saved ? (
              <span className="inline-flex items-center gap-1.5">
                <KeyRound className="size-3.5" />
                Clé enregistrée
              </span>
            ) : null}
          </p>
          {modesUsing.length ? (
            <p className="mt-1 text-[11.5px] font-semibold leading-5 text-brand-700 dark:text-brand-200">
              Choisi pour : {modesUsing.map((mode) => modeLabels[mode]).join(', ')}
            </p>
          ) : null}
        </div>
        {active ? (
          <span className="inline-flex h-9 shrink-0 items-center gap-1.5 self-start rounded-full border border-success-line bg-success-soft px-3 text-[12.5px] font-semibold text-success">
            <Check className="size-3.5" strokeWidth={2.8} />
            Actif
          </span>
        ) : (
          <Button
            type="button"
            size="sm"
            variant="soft"
            className="shrink-0 self-start"
            loading={activating}
            disabled={busy}
            onClick={onActivate}
            aria-label={`Activer « ${profile.name} »`}
          >
            Activer
          </Button>
        )}
      </div>
      <div className="-mx-2 mt-2 flex flex-wrap gap-1">
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="px-2 text-[12.5px]"
          loading={test.isPending}
          onClick={() => test.mutate()}
          aria-label={`Tester « ${profile.name} »`}
        >
          {test.isPending ? null : <PlugZap className="size-3.5" />}
          Tester
        </Button>
        {actions.map(({ label, icon: Icon, onClick }) => (
          <Button
            key={label}
            type="button"
            size="sm"
            variant="ghost"
            className={cn(
              'px-2 text-[12.5px]',
              label === 'Supprimer' && 'hover:bg-danger-soft hover:text-danger',
            )}
            disabled={busy}
            onClick={onClick}
            aria-label={`${label} « ${profile.name} »`}
          >
            <Icon className="size-3.5" />
            {label}
          </Button>
        ))}
      </div>
      <TestResult result={test.data} error={test.error} />
    </>
  )
}

/** Profile, model and context of one mode, without duplicating the profile. */
function ModeForm({
  mode,
  choice,
  profiles,
  activeName,
  saving,
  onSave,
  onCancel,
}: {
  mode: AiMode
  choice: AiModeChoice
  profiles: AiProfile[]
  activeName: string
  saving: boolean
  onSave: (choice: AiModeChoice) => void
  onCancel: () => void
}) {
  const id = useId()
  const firstRef = useRef<HTMLSelectElement>(null)
  const [profileId, setProfileId] = useState(choice.profile)
  const profile = profiles.find((item) => item.id === profileId)
  const [model, setModel] = useState(choice.model ?? profile?.model ?? '')
  const [context, setContext] = useState(
    String(choice.context_tokens ?? profile?.context_tokens ?? ''),
  )
  const [ownSources, setOwnSources] = useState(choice.own_sources)

  useEffect(() => firstRef.current?.focus(), [])

  const models = useQuery({
    queryKey: ['ai-mode-models', id, profileId],
    queryFn: ({ signal }) =>
      listAiModels(
        profileId,
        { ...connectionInput(draftFrom(profile ?? null)), model: '' },
        signal,
      ),
    enabled: profile !== undefined,
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  const state: ModelsState = models.isFetching
    ? { step: 'loading' }
    : models.data
      ? { step: 'ready', list: models.data }
      : { step: 'failed', message: errorMessage(models.error) }
  const known = findModel(models.data, model)

  function pickProfile(next: string | null) {
    const picked = profiles.find((item) => item.id === next)
    setProfileId(next)
    setModel(picked?.model ?? '')
    setContext(String(picked?.context_tokens ?? ''))
    setOwnSources(false)
  }

  /** The permission was given to another model: it is asked again. */
  function pickModel(name: string, suggested: number | null) {
    setModel(name)
    setContext(String(name === profile?.model ? profile.context_tokens : (suggested ?? '')))
    setOwnSources(false)
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!profile) return onSave(followActive)
    const name = model.trim()
    const same = name === profile.model && Number(context) === profile.context_tokens
    onSave({
      profile: profile.id,
      model: same ? null : name,
      context_tokens: same ? null : Number(context),
      own_sources: ownSources,
    })
  }

  return (
    <form
      onSubmit={submit}
      aria-label={`Modèle : ${modeLabels[mode]}`}
      className="mt-3 space-y-4 rounded-2xl border border-line p-4"
    >
      <div>
        <label htmlFor={`${id}-profile`} className={labelClasses}>
          Paramétrage
        </label>
        <select
          ref={firstRef}
          id={`${id}-profile`}
          value={profileId ?? ''}
          onChange={(event) => pickProfile(event.target.value || null)}
          className={fieldClasses}
        >
          <option value="">Suivre le paramétrage actif ({activeName})</option>
          {profiles.map((item) => (
            <option key={item.id} value={item.id}>
              Toujours « {item.name} »
            </option>
          ))}
        </select>
        {profile ? null : (
          <p className={helpClasses}>
            Choisissez un paramétrage pour prendre un autre modèle de son serveur, sans le dupliquer.
          </p>
        )}
      </div>
      {profile ? (
        <>
          <ModelField
            value={model}
            state={state}
            onPick={(picked) => pickModel(picked.name, picked.suggested_context)}
            onType={(name) => pickModel(name, null)}
            onRefresh={() => void models.refetch()}
          />
          <ContextField
            value={context}
            saved={
              model === (choice.model ?? profile.model) && profileId === choice.profile
                ? (choice.context_tokens ?? profile.context_tokens)
                : model === profile.model
                  ? profile.context_tokens
                  : undefined
            }
            model={known}
            ollama={profile.provider === 'ollama'}
            problem={model ? contextProblem(context, known) : null}
            onChange={setContext}
          />
        </>
      ) : null}
      {mode === 'chat' ? (
        <div className="rounded-xl border border-line bg-surface-soft p-3.5">
          <label
            className={cn(
              'flex items-start gap-2.5 text-[13px] font-semibold text-ink',
              !profile && 'opacity-60',
            )}
          >
            <input
              type="checkbox"
              checked={ownSources}
              disabled={!profile}
              onChange={(event) => setOwnSources(event.target.checked)}
              aria-describedby={`${id}-sources`}
              className="mt-0.5 size-4 shrink-0 accent-brand"
            />
            Ce modèle peut utiliser ses propres sources
          </label>
          <div id={`${id}-sources`}>
            <p className={helpClasses}>
              {profile
                ? 'Pour un assistant ou une passerelle branchés sur une base documentaire. La transcription reste prioritaire ; ce qui n’en vient pas est signalé comme non vérifié.'
                : 'Choisissez d’abord un paramétrage pour le chat : cette autorisation vaut pour un modèle précis.'}
            </p>
            {profile ? (
              <p className="mt-1.5 flex gap-2 text-[11.5px] leading-5 text-warning">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                <span>
                  Ce service reçoit le texte de la transcription et peut le transmettre ailleurs, même
                  s’il est sur votre réseau privé. L’application ne peut pas le vérifier.
                </span>
              </p>
            ) : null}
          </div>
        </div>
      ) : null}
      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <Button type="button" variant="secondary" onClick={onCancel}>
          Annuler
        </Button>
        <Button type="submit" loading={saving}>
          Enregistrer
        </Button>
      </div>
    </form>
  )
}

type Change =
  | { type: 'activate'; id: string }
  | { type: 'assign'; mode: AiMode; id: string | null; choice: AiModeChoice }
  | { type: 'duplicate'; id: string }
  | { type: 'delete'; id: string }

function Profiles({ settings }: { settings: AiSettings }) {
  const queryClient = useQueryClient()
  const newRef = useRef<HTMLButtonElement>(null)
  const listRef = useRef<HTMLUListElement>(null)
  // Profile being edited, or 'new'.
  const [editing, setEditing] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<AiProfile | null>(null)
  const [editingMode, setEditingMode] = useState<AiMode | null>(null)
  const { profiles, active } = settings
  const nameOf = (id: string | null) => profiles.find((profile) => profile.id === id)?.name ?? ''
  const modesOf = (id: string) => modes.filter((mode) => settings.modes[mode].profile === id)

  const applied = (saved: AiSettings) => {
    queryClient.setQueryData(['ai-settings'], saved)
    void queryClient.invalidateQueries({ queryKey: ['config'] })
  }

  const change = useMutation({
    mutationFn: ({ request, confirmed }: { request: Change; confirmed: boolean }) => {
      if (request.type === 'activate') return activateAiProfile(request.id, confirmed)
      if (request.type === 'assign') return assignAiMode(request.mode, request.choice, confirmed)
      if (request.type === 'duplicate') return duplicateAiProfile(request.id)
      return deleteAiProfile(request.id)
    },
    onSuccess: (saved, { request }) => {
      applied(saved)
      const name = saved.profiles.find((profile) => profile.id === request.id)?.name
      if (request.type === 'activate') {
        toast.success(`« ${name} » est actif`)
        focusProfile(request.id)
      } else if (request.type === 'assign') {
        toast.success(
          `${modeLabels[request.mode]} : ${name ? `« ${name} »` : 'paramétrage actif'}`,
        )
        closeMode(request.mode)
      } else if (request.type === 'duplicate') {
        toast.success('Paramétrage dupliqué', {
          description: 'La copie n’est pas active. Sa clé API, s’il y en a une, est copiée aussi.',
        })
      } else {
        setDeleting(null)
        toast.success('Paramétrage supprimé')
        window.setTimeout(() => newRef.current?.focus())
      }
    },
    onError: (error, { request }) => {
      if (needsConfirmation(error)) return
      setDeleting(null)
      toast.error(
        request.type === 'delete' ? 'Suppression impossible' : 'Changement impossible',
        { description: errorMessage(error) },
      )
      void queryClient.invalidateQueries({ queryKey: ['ai-settings'] })
    },
  })
  const run = (request: Change) => change.mutate({ request, confirmed: false })
  const pending = change.isPending ? change.variables.request : null

  /** The button which had the focus is gone: give it to the profile itself. */
  function focusProfile(id: string | null) {
    window.setTimeout(() => {
      const item = id && listRef.current?.querySelector<HTMLElement>(`[data-profile="${id}"]`)
      if (item) item.focus()
      else newRef.current?.focus()
    })
  }

  function closeMode(mode: AiMode) {
    setEditingMode(null)
    window.setTimeout(() => document.getElementById(`mode-${mode}`)?.focus())
  }

  function closeForm() {
    focusProfile(editing)
    setEditing(null)
  }

  const form = (profile: AiProfile | null) => (
    <ProfileForm
      profile={profile}
      first={!profiles.length}
      onSaved={(saved) => {
        applied(saved)
        closeForm()
      }}
      onCancel={closeForm}
    />
  )
  const blocked = deleting !== null && deleting.id === active && profiles.length > 1
  const lostModes = deleting ? modesOf(deleting.id) : []

  return (
    <div className="mt-7 max-w-3xl space-y-5">
      <section className="surface p-5 sm:p-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <SectionTitle
            icon={Server}
            title={profiles.length ? 'Paramétrages' : 'Premier paramétrage'}
            description={
              profiles.length
                ? 'Un seul est actif à la fois. Une génération déjà lancée garde le sien.'
                : 'Il sera actif dès son enregistrement'
            }
          />
          {profiles.length ? (
            <Button
              ref={newRef}
              type="button"
              size="sm"
              variant="secondary"
              className="shrink-0"
              disabled={editing === 'new'}
              onClick={() => setEditing('new')}
            >
              <Plus className="size-4" />
              Nouveau
            </Button>
          ) : null}
        </div>

        {profiles.length ? null : <div className="mt-5">{form(null)}</div>}
        {profiles.length && editing === 'new' ? (
          <div className="mt-5 rounded-2xl border border-line p-4">{form(null)}</div>
        ) : null}
        {profiles.length ? (
          <ul ref={listRef} className="mt-5 space-y-3" aria-label="Paramétrages enregistrés">
            {profiles.map((profile) => (
              <li
                key={profile.id}
                data-profile={profile.id}
                tabIndex={-1}
                aria-label={`${profile.name}${profile.id === active ? ', actif' : ''}`}
                className={cn(
                  'rounded-2xl border p-4 outline-none transition focus-visible:ring-4 focus-visible:ring-brand/20',
                  profile.id === active ? 'border-brand' : 'border-line',
                )}
              >
                {editing === profile.id ? (
                  form(profile)
                ) : (
                  <ProfileRow
                    // A changed profile forgets the result of its last test.
                    key={JSON.stringify([profile.base_url, profile.model, profile.key_saved])}
                    profile={profile}
                    active={profile.id === active}
                    modesUsing={modesOf(profile.id)}
                    busy={change.isPending}
                    activating={pending?.type === 'activate' && pending.id === profile.id}
                    onActivate={() => run({ type: 'activate', id: profile.id })}
                    onEdit={() => setEditing(profile.id)}
                    onDuplicate={() => run({ type: 'duplicate', id: profile.id })}
                    onDelete={() => setDeleting(profile)}
                  />
                )}
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      {profiles.length ? (
        <section id="modes" className="surface scroll-mt-6 p-5 sm:p-6">
          <SectionTitle
            icon={SlidersHorizontal}
            title="Réglage par mode"
            description="Trois tâches différentes : donnez à chacune le modèle qui lui convient"
          />
          <ul className="mt-4 divide-y divide-line" aria-label="Modèle de chaque mode">
            {modes.map((mode) => {
              const choice = settings.modes[mode]
              const used = profiles.find(({ id }) => id === (choice.profile ?? active))
              return (
                <li
                  key={mode}
                  id={`mode-${mode}`}
                  tabIndex={-1}
                  className="rounded-lg py-4 outline-none last:pb-0 focus-visible:ring-4 focus-visible:ring-brand/20"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <h3 className="text-[13.5px] font-semibold text-ink">{modeLabels[mode]}</h3>
                      <p className="mt-0.5 text-[12px] leading-5 text-ink-muted">
                        {modeNeeds[mode]}
                      </p>
                      {used ? (
                        <p className="mt-1.5 break-words text-[12.5px] leading-5 text-ink-soft">
                          <span className="font-semibold text-ink">
                            {choice.model ?? used.model}
                          </span>{' '}
                          · {tokens(choice.context_tokens ?? used.context_tokens)} ·{' '}
                          {choice.profile ? `« ${used.name} »` : `paramétrage actif (« ${used.name} »)`}
                        </p>
                      ) : null}
                      {choice.own_sources ? (
                        <p className="mt-1 text-[11.5px] font-semibold leading-5 text-warning">
                          Peut utiliser ses propres sources
                        </p>
                      ) : null}
                    </div>
                    {editingMode === mode ? null : (
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        className="shrink-0"
                        disabled={change.isPending}
                        onClick={() => setEditingMode(mode)}
                        aria-label={`Modifier le modèle : ${modeLabels[mode]}`}
                      >
                        <Pencil className="size-3.5" />
                        Modifier
                      </Button>
                    )}
                  </div>
                  {editingMode === mode ? (
                    <ModeForm
                      mode={mode}
                      choice={choice}
                      profiles={profiles}
                      activeName={nameOf(active)}
                      saving={change.isPending}
                      onSave={(next) =>
                        run({ type: 'assign', mode, id: next.profile, choice: next })
                      }
                      onCancel={() => closeMode(mode)}
                    />
                  ) : null}
                </li>
              )
            })}
          </ul>
        </section>
      ) : null}

      <ExternalModal
        error={change.error}
        action={change.variables?.request.type === 'activate' ? 'Accepter et activer' : 'Accepter'}
        loading={change.isPending}
        onAccept={() =>
          change.variables && change.mutate({ request: change.variables.request, confirmed: true })
        }
        onClose={() => change.reset()}
      />
      <Modal
        open={deleting !== null}
        onClose={() => setDeleting(null)}
        tone="danger"
        title={
          blocked ? 'Ce paramétrage est actif' : `Supprimer « ${deleting?.name ?? ''} » ?`
        }
        description={
          blocked
            ? 'Activez un autre paramétrage avant de supprimer celui-ci.'
            : [
                'Le paramétrage et sa clé API seront effacés.',
                lostModes.length
                  ? `${lostModes.map((mode) => modeLabels[mode]).join(', ')} : « ${nameOf(active)} », le paramétrage actif, prendra le relais.`
                  : '',
                profiles.length === 1
                  ? 'C’est le dernier : les fonctions IA ne seront plus disponibles.'
                  : '',
                'Les comptes-rendus, actions et conversations déjà enregistrés restent disponibles.',
              ]
                .filter(Boolean)
                .join(' ')
        }
        footer={
          <>
            <Button type="button" variant="secondary" onClick={() => setDeleting(null)}>
              {blocked ? 'Compris' : 'Annuler'}
            </Button>
            {blocked ? null : (
              <Button
                type="button"
                variant="danger"
                loading={change.isPending}
                onClick={() => deleting && run({ type: 'delete', id: deleting.id })}
              >
                Supprimer
              </Button>
            )}
          </>
        }
      />
    </div>
  )
}

export function AiSettingsPage() {
  const settings = useQuery({
    queryKey: ['ai-settings'],
    queryFn: getAiSettings,
  })

  return (
    <div className="pb-12">
      <h1 className="text-[26px] font-extrabold tracking-[-0.04em] text-ink sm:text-[32px]">
        Réglages IA
      </h1>
      <p className="mt-2 max-w-2xl text-[13px] leading-6 text-ink-muted">
        Le compte-rendu, les actions et le chat utilisent un modèle de langage que vous choisissez :
        votre serveur Ollama, ou un service compatible OpenAI. Enregistrez autant de paramétrages
        que nécessaire ; celui qui est actif sert aux trois modes, sauf si vous{' '}
        {settings.data?.configured ? (
          <a
            href="#modes"
            className="font-semibold text-brand-700 underline underline-offset-2 dark:text-brand-200"
          >
            choisissez un modèle par mode
          </a>
        ) : (
          'choisissez un modèle par mode'
        )}
        .
      </p>
      {settings.isLoading ? (
        <div className="mt-7 max-w-3xl space-y-5" aria-label="Chargement des réglages">
          <div className="skeleton h-96 w-full rounded-2xl" />
          <div className="skeleton h-48 w-full rounded-2xl" />
        </div>
      ) : settings.isError || !settings.data ? (
        <div className="surface mt-7 flex max-w-3xl flex-col items-center px-6 py-12 text-center">
          <AlertCircle className="size-6 text-danger" />
          <p className="mt-3 text-[13px] text-ink-soft">{errorMessage(settings.error)}</p>
          <Button variant="secondary" className="mt-5" onClick={() => void settings.refetch()}>
            <RefreshCw className="size-4" />
            Réessayer
          </Button>
        </div>
      ) : (
        <Profiles settings={settings.data} />
      )}
    </div>
  )
}
