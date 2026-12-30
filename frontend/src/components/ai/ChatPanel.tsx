import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  ArrowLeft,
  ChevronRight,
  Info,
  LoaderCircle,
  MessageSquareText,
  Pencil,
  RefreshCw,
  SearchX,
  Send,
  Square,
  Trash2,
} from 'lucide-react'

import {
  ApiError,
  askAi,
  deleteAiChat,
  getAiChat,
  renameAiChat,
  retryAiAnswer,
  stopAiAnswer,
} from '../../lib/api'
import { formatDateTime } from '../../lib/format'
import type { AiChat, AiChatMessage, AiState } from '../../lib/types'
import { isActive } from '../../hooks/useAiState'
import { Button } from '../Button'
import { Modal } from '../Modal'
import { RichText } from './RichText'
import { ChatSources } from '../Folders'
import {
  EmptyState,
  ExternalNotice,
  NotConfigured,
  TimeButton,
  errorText,
  phaseLabel,
  showError,
} from './shared'

const MAX_QUESTION = 4000
const suggestions = [
  'Quels sont les points les plus importants ?',
  'Qu’est-ce qui a été décidé, et pourquoi ?',
  'Quels chiffres sont cités ?',
]
const iconButtonClasses =
  'grid size-9 shrink-0 place-items-center rounded-lg text-ink-muted transition hover:bg-surface-muted hover:text-ink'

function Composer({
  onSend,
  onStop,
  sending,
  answering,
  disabled,
}: {
  onSend: (question: string) => Promise<unknown>
  onStop?: () => void
  sending: boolean
  answering: boolean
  disabled?: boolean
}) {
  const [text, setText] = useState('')
  const field = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    const element = field.current
    if (!element) return
    element.style.height = 'auto'
    element.style.height = `${Math.min(element.scrollHeight, 160)}px`
  }, [text])

  const send = () => {
    const question = text.trim()
    if (!question || sending || answering || disabled) return
    // The question stays in the field when it could not be sent.
    onSend(question).then(
      () => setText(''),
      () => undefined,
    )
  }
  const handleKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      send()
    }
  }

  return (
    <div className="flex items-end gap-2 border-t border-line bg-surface p-3 sm:px-4">
      <textarea
        ref={field}
        rows={1}
        value={text}
        maxLength={MAX_QUESTION}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={handleKey}
        disabled={disabled}
        aria-label="Votre question"
        placeholder="Posez une question sur la vidéo"
        className="min-h-11 min-w-0 flex-1 resize-none rounded-xl border border-line bg-surface-soft px-3.5 py-2.5 text-[16px] leading-6 text-ink outline-none transition placeholder:text-ink-faint focus:border-brand/50 focus:bg-surface focus:ring-4 focus:ring-brand/10 disabled:opacity-60 sm:text-[14px]"
      />
      {answering && onStop ? (
        <Button type="button" variant="secondary" onClick={onStop}>
          <Square className="size-3.5 fill-current" />
          Arrêter
        </Button>
      ) : (
        <Button
          type="button"
          onClick={send}
          loading={sending}
          disabled={disabled || !text.trim()}
          aria-label="Envoyer"
          className="w-11 px-0"
        >
          {sending ? null : <Send className="size-4" />}
        </Button>
      )}
    </div>
  )
}

function AnswerBubble({
  message,
  chat,
  last,
  onRetry,
  retrying,
  onJump,
}: {
  message: AiChatMessage
  chat: AiChat
  last: boolean
  onRetry: () => void
  retrying: boolean
  onJump: (seconds: number) => void
}) {
  const pending = message.status === 'pending'
  const outside = message.content.includes('⟦')
  const unsourced =
    message.status === 'completed' &&
    message.citations.length === 0 &&
    !message.not_found &&
    !outside
  return (
    <div className="min-w-0">
      {message.not_found ? (
        <p className="mb-2 inline-flex items-center gap-1.5 rounded-full bg-warning-soft px-2.5 py-1 text-[12px] font-semibold text-warning">
          <SearchX className="size-3.5" />
          Absent de la transcription
        </p>
      ) : null}
      {message.content ? (
        <RichText text={message.content} citations={message.citations} onJump={onJump} />
      ) : null}
      {pending ? (
        <p className="mt-2 flex items-center gap-2 text-[12.5px] text-ink-muted" role="status">
          <LoaderCircle className="size-3.5 animate-spin" aria-hidden />
          {chat.job && isActive(chat.job) ? phaseLabel(chat.job) : 'Préparation'}…
        </p>
      ) : null}
      {message.citations.length > 0 && !pending ? (
        <details
          className="mt-3 rounded-xl border border-line bg-surface-soft"
          open={message.citations.length <= 3}
        >
          <summary className="cursor-pointer px-3.5 py-2.5 text-[12px] font-semibold text-ink-soft">
            {message.citations.length > 1
              ? `${message.citations.length} passages cités`
              : 'Passage cité'}
          </summary>
          <ul className="space-y-2 border-t border-line px-3.5 py-3">
            {message.citations.map((citation) => (
              <li
                key={citation.segment}
                className="grid grid-cols-[auto_minmax(0,1fr)] gap-2.5 text-[12.5px] leading-5 text-ink-soft"
              >
                <span>
                  <TimeButton start={citation.start} onJump={onJump} label={citation.text} />
                </span>
                <span>« {citation.text} »</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {!pending ? <ChatSources sources={message.sources ?? []} /> : null}
      {outside ? (
        <p className="mt-2 flex gap-2 text-[12px] leading-5 text-warning">
          <Info className="mt-0.5 size-3.5 shrink-0" />
          Les passages « Hors transcription » viennent du modèle ou de ses sources : l’application ne
          les a pas vérifiés.
        </p>
      ) : null}
      {unsourced ? (
        <p className="mt-2 flex gap-2 text-[12px] leading-5 text-warning">
          <Info className="mt-0.5 size-3.5 shrink-0" />
          Cette réponse ne cite aucun passage : vérifiez-la dans la transcription.
        </p>
      ) : null}
      {message.skipped_messages > 0 ? (
        <p className="mt-2 text-[12px] leading-5 text-ink-muted">
          Conversation longue : les {message.skipped_messages} premiers messages n’ont pas été
          relus par le modèle.
        </p>
      ) : null}
      {message.status === 'failed' ? (
        <p role="alert" className="mt-2 flex gap-2 text-[12.5px] leading-5 text-danger">
          <AlertCircle className="mt-0.5 size-4 shrink-0" />
          {message.error_message}
        </p>
      ) : null}
      {message.status === 'cancelled' ? (
        <p className="mt-2 text-[12.5px] text-ink-muted">Réponse arrêtée.</p>
      ) : null}
      {last && !pending ? (
        <button
          type="button"
          onClick={onRetry}
          disabled={retrying}
          className="mt-2 inline-flex items-center gap-1.5 py-1 text-[12px] font-semibold text-ink-muted transition hover:text-brand-700 disabled:opacity-50"
        >
          <RefreshCw className="size-3.5" />
          {message.status === 'completed' ? 'Répondre autrement' : 'Réessayer'}
        </button>
      ) : null}
    </div>
  )
}

function Conversation({
  transcriptionId,
  chatId,
  configured,
  onBack,
  onJump,
}: {
  transcriptionId: string
  chatId: string
  configured: boolean
  onBack: () => void
  onJump: (seconds: number) => void
}) {
  const queryClient = useQueryClient()
  const key = ['ai-chat', transcriptionId, chatId]
  const [renaming, setRenaming] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)
  const closeRename = useCallback(() => setRenaming(null), [])
  const closeDelete = useCallback(() => setDeleting(false), [])
  const scroller = useRef<HTMLDivElement>(null)
  const atBottom = useRef(true)

  const chat = useQuery({
    queryKey: key,
    queryFn: () => getAiChat(transcriptionId, chatId),
    staleTime: 0,
    // Safety net when the WebSocket is blocked by a proxy.
    refetchInterval: (current) =>
      current.state.data?.messages.some((message) => message.status === 'pending') ? 3000 : false,
  })
  const applied = (next: AiChat) => queryClient.setQueryData(key, next)
  const changed = () =>
    void queryClient.invalidateQueries({ queryKey: ['ai', transcriptionId] })

  const ask = useMutation({
    mutationFn: (question: string) => askAi(transcriptionId, chatId, question),
    onSuccess: (next) => {
      atBottom.current = true
      applied(next)
      changed()
    },
    onError: showError('Envoi impossible'),
  })
  const stop = useMutation({
    mutationFn: () => stopAiAnswer(transcriptionId, chatId),
    onSuccess: applied,
    onError: showError('Arrêt impossible'),
  })
  const retry = useMutation({
    mutationFn: () => retryAiAnswer(transcriptionId, chatId),
    onSuccess: applied,
    onError: showError('Nouvel essai impossible'),
  })
  const rename = useMutation({
    mutationFn: (title: string) => renameAiChat(transcriptionId, chatId, title),
    onSuccess: ({ title }) => {
      setRenaming(null)
      queryClient.setQueryData<AiChat>(key, (old) => old && { ...old, title })
      changed()
    },
    onError: showError('Renommage impossible'),
  })
  const remove = useMutation({
    mutationFn: () => deleteAiChat(transcriptionId, chatId),
    onSuccess: () => {
      onBack()
      changed()
      queryClient.removeQueries({ queryKey: key })
    },
    onError: showError('Suppression impossible'),
  })

  const messages = chat.data?.messages ?? []
  const lastMessage = messages[messages.length - 1]
  // Follow the answer, unless the reader has scrolled up.
  useEffect(() => {
    const element = scroller.current
    if (element && atBottom.current) element.scrollTop = element.scrollHeight
  }, [lastMessage])

  if (chat.isPending) {
    return (
      <div className="space-y-3 p-5" aria-label="Chargement de la conversation">
        <div className="skeleton h-10 w-2/3" />
        <div className="skeleton h-24 w-full" />
      </div>
    )
  }
  if (!chat.data) {
    const gone = chat.error instanceof ApiError && chat.error.status === 404
    return (
      <EmptyState
        icon={AlertCircle}
        title={gone ? 'Conversation introuvable' : 'Chargement impossible'}
        action={
          <Button
            variant="secondary"
            onClick={() => (gone ? onBack() : void chat.refetch())}
          >
            {gone ? 'Voir les conversations' : 'Réessayer'}
          </Button>
        }
      >
        {errorText(chat.error)}
      </EmptyState>
    )
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-center gap-1 border-b border-line px-2 py-2 sm:px-3">
        <button
          type="button"
          onClick={onBack}
          className={iconButtonClasses}
          aria-label="Toutes les conversations"
        >
          <ArrowLeft className="size-4" />
        </button>
        <h3 className="min-w-0 flex-1 truncate text-[13.5px] font-bold text-ink">
          {chat.data.title}
        </h3>
        <button
          type="button"
          onClick={() => setRenaming(chat.data.title)}
          className={iconButtonClasses}
          aria-label="Renommer la conversation"
        >
          <Pencil className="size-4" />
        </button>
        <button
          type="button"
          onClick={() => setDeleting(true)}
          className={`${iconButtonClasses} hover:text-danger`}
          aria-label="Supprimer la conversation"
        >
          <Trash2 className="size-4" />
        </button>
      </div>

      <div
        ref={scroller}
        onScroll={(event) => {
          const { scrollTop, scrollHeight, clientHeight } = event.currentTarget
          atBottom.current = scrollHeight - scrollTop - clientHeight < 60
        }}
        className="max-h-[65dvh] min-h-[320px] flex-1 space-y-6 overflow-y-auto overscroll-contain px-4 py-5 sm:px-5 lg:max-h-[calc(100vh-330px)]"
      >
        {messages.map((message) =>
          message.role === 'user' ? (
            <p
              key={message.id}
              className="ml-auto w-fit max-w-[88%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-brand-soft px-4 py-2.5 text-[14px] leading-6 text-ink"
            >
              {message.content}
            </p>
          ) : (
            <AnswerBubble
              key={message.id}
              message={message}
              chat={chat.data}
              last={message.id === lastMessage?.id && configured}
              onRetry={() => retry.mutate()}
              retrying={retry.isPending}
              onJump={onJump}
            />
          ),
        )}
      </div>

      <Composer
        onSend={(question) => ask.mutateAsync(question)}
        onStop={() => stop.mutate()}
        sending={ask.isPending}
        answering={lastMessage?.status === 'pending'}
        disabled={!configured}
      />

      <Modal open={renaming !== null} onClose={closeRename} title="Renommer la conversation">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (renaming?.trim()) rename.mutate(renaming)
          }}
        >
          <input
            value={renaming ?? ''}
            onChange={(event) => setRenaming(event.target.value)}
            maxLength={200}
            aria-label="Nom de la conversation"
            className="h-11 w-full rounded-xl border border-line bg-surface-soft px-3.5 text-[14px] text-ink outline-none focus:border-brand/50 focus:ring-4 focus:ring-brand/10"
          />
          <div className="mt-4 flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={closeRename}>
              Annuler
            </Button>
            <Button type="submit" loading={rename.isPending} disabled={!renaming?.trim()}>
              Renommer
            </Button>
          </div>
        </form>
      </Modal>
      <Modal
        open={deleting}
        onClose={closeDelete}
        tone="danger"
        title="Supprimer cette conversation ?"
        description={`« ${chat.data.title} » et ses réponses seront effacées.`}
        footer={
          <>
            <Button variant="secondary" onClick={closeDelete}>
              Annuler
            </Button>
            <Button variant="danger" loading={remove.isPending} onClick={() => remove.mutate()}>
              Supprimer
            </Button>
          </>
        }
      />
    </div>
  )
}

export function ChatPanel({
  transcriptionId,
  state,
  onJump,
}: {
  transcriptionId: string
  state: AiState
  onJump: (seconds: number) => void
}) {
  const queryClient = useQueryClient()
  // In the address, so that a reload comes back to the same conversation.
  const [search, setSearch] = useSearchParams()
  const chatId = search.get('conversation')
  const open = (id: string | null) =>
    setSearch(id ? { onglet: 'chat', conversation: id } : { onglet: 'chat' }, {
      preventScrollReset: true,
    })
  const start = useMutation({
    mutationFn: (question: string) => askAi(transcriptionId, null, question),
    onSuccess: (chat) => {
      queryClient.setQueryData(['ai-chat', transcriptionId, chat.id], chat)
      void queryClient.invalidateQueries({ queryKey: ['ai', transcriptionId] })
      open(chat.id)
    },
    onError: showError('Envoi impossible'),
  })

  if (chatId) {
    return (
      <Conversation
        key={chatId}
        transcriptionId={transcriptionId}
        chatId={chatId}
        configured={state.configured}
        onBack={() => open(null)}
        onJump={onJump}
      />
    )
  }
  if (!state.configured && state.chats.length === 0) return <NotConfigured />

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex-1">
        <ChatHome state={state} onOpen={open}>
          <div className="mt-5 flex flex-wrap justify-center gap-2">
            {suggestions.map((question) => (
              <button
                key={question}
                type="button"
                disabled={start.isPending || !state.configured}
                onClick={() => start.mutate(question)}
                className="rounded-full border border-line bg-surface px-3.5 py-2 text-[12.5px] font-medium text-ink-soft transition hover:border-brand/40 hover:text-brand-700 disabled:opacity-50"
              >
                {question}
              </button>
            ))}
          </div>
          <ExternalNotice />
        </ChatHome>
      </div>
      <Composer
        onSend={(question) => start.mutateAsync(question)}
        sending={start.isPending}
        answering={false}
        disabled={!state.configured}
      />
    </div>
  )
}

function ChatHome({
  state,
  onOpen,
  children,
}: {
  state: AiState
  onOpen: (id: string) => void
  children: ReactNode
}) {
  return (
    <>
      <div className="px-5 pb-6 pt-9 text-center">
        <MessageSquareText className="mx-auto size-7 text-brand" strokeWidth={1.8} />
        <h3 className="mt-3 text-[19px] font-extrabold tracking-[-0.03em] text-ink">
          Nouvelle conversation
        </h3>
        <p className="mx-auto mt-1.5 max-w-md text-[13px] leading-6 text-ink-muted">
          Les réponses s’appuient sur la transcription et citent les passages. Si l’information n’y
          est pas, le modèle doit le dire.
        </p>
        {children}
      </div>
      {state.chats.length > 0 ? (
        <section className="border-t border-line px-3 py-4 sm:px-4">
          <h4 className="px-2 text-[12px] font-bold uppercase tracking-[0.1em] text-ink-muted">
            Reprendre
          </h4>
          <ul className="mt-1.5 max-h-72 overflow-y-auto">
            {state.chats.map((chat) => (
              <li key={chat.id}>
                <button
                  type="button"
                  onClick={() => onOpen(chat.id)}
                  className="flex w-full items-center gap-3 rounded-xl px-2 py-2.5 text-left transition hover:bg-surface-soft"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13.5px] font-semibold text-ink">
                      {chat.title}
                    </span>
                    <span className="text-[12px] text-ink-muted">
                      {formatDateTime(chat.updated_at)}
                    </span>
                  </span>
                  <ChevronRight className="size-4 shrink-0 text-ink-faint" />
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  )
}
