import type {
  AiChat,
  AiChatSummary,
  AiConnectionInput,
  AiCorrection,
  AiCorrectionPreview,
  AiItem,
  AiItemChanges,
  AiJob,
  AiMode,
  AiModeChoice,
  AiModelList,
  AiProfileInput,
  AiSettings,
  AiState,
  AiTestResult,
  ApiErrorPayload,
  AppConfig,
  EngineStatus,
  Folder,
  FolderLink,
  FolderSkul,
  SkulSettings,
  SkulSettingsIn,
  OpenWebUIBase,
  OpenWebUIChoices,
  TranscriptionKnowledge,
  HistoryEntry,
  TranscriptionDetail,
  TranscriptionList,
  TranscriptionSummary,
  Vocabulary,
  VoicePassage,
  VoicesState,
} from './types'

export class ApiError extends Error {
  status: number
  code: string
  details: Record<string, unknown>

  constructor(
    message: string,
    status = 0,
    code = 'network_error',
    details: Record<string, unknown> = {},
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
  }
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
  let payload: ApiErrorPayload | null = null
  try {
    payload = (await response.json()) as ApiErrorPayload
  } catch {
    payload = null
  }
  return new ApiError(
    payload?.error?.message ?? 'La requête a échoué. Réessayez.',
    response.status,
    payload?.error?.code ?? 'http_error',
    payload?.error?.details ?? {},
  )
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      ...init,
      headers: {
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        ...(init?.headers ?? {}),
      },
    })
  } catch {
    throw new ApiError(
      'Impossible de joindre le serveur. Vérifiez que le backend est démarré.',
      0,
      'network_error',
    )
  }
  if (!response.ok) {
    throw await parseErrorResponse(response)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export function getConfig(): Promise<AppConfig> {
  return request<AppConfig>('/api/config')
}

export function getEngineStatus(): Promise<EngineStatus> {
  return request<EngineStatus>('/health/whisper')
}

export function listTranscriptions(options?: {
  q?: string
  sort?: 'recent' | 'oldest'
  limit?: number
  /** A folder, or 'none' for the transcriptions without one. */
  folder?: string
}): Promise<TranscriptionList> {
  const params = new URLSearchParams()
  if (options?.folder) params.set('folder', options.folder)
  if (options?.q?.trim()) params.set('q', options.q.trim())
  if (options?.sort) params.set('sort', options.sort)
  if (options?.limit) params.set('limit', String(options.limit))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return request<TranscriptionList>(`/api/transcriptions${suffix}`)
}

export function getTranscription(id: string): Promise<TranscriptionDetail> {
  return request<TranscriptionDetail>(`/api/transcriptions/${encodeURIComponent(id)}`)
}

export function deleteTranscription(id: string): Promise<{ id: string; deleted: boolean }> {
  return request<{ id: string; deleted: boolean }>(
    `/api/transcriptions/${encodeURIComponent(id)}`,
    { method: 'DELETE' },
  )
}

export function retryTranscription(id: string): Promise<TranscriptionSummary> {
  return request<TranscriptionSummary>(`/api/transcriptions/${encodeURIComponent(id)}/retry`, {
    method: 'POST',
  })
}

export function getHistory(id: string): Promise<HistoryEntry[]> {
  return request<HistoryEntry[]>(`/api/transcriptions/${encodeURIComponent(id)}/history`)
}

export function getVocabulary(): Promise<Vocabulary> {
  return request<Vocabulary>('/api/vocabulary')
}

export function saveVocabulary(terms: string[]): Promise<Vocabulary> {
  return request<Vocabulary>('/api/vocabulary', {
    method: 'PUT',
    body: JSON.stringify({ terms }),
  })
}

export function importYoutube(
  url: string,
  vocabulary: string,
  folderId: string | null,
): Promise<TranscriptionSummary> {
  return request<TranscriptionSummary>('/api/transcriptions/youtube', {
    method: 'POST',
    body: JSON.stringify({ url, vocabulary: [vocabulary], folder_id: folderId }),
  })
}

export function uploadVideo(
  file: File,
  vocabulary: string,
  folderId: string | null,
  onProgress: (percent: number) => void,
): Promise<TranscriptionSummary> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/transcriptions/upload')
    xhr.responseType = 'text'

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        onProgress(Math.round((event.loaded / event.total) * 100))
      }
    }

    xhr.onerror = () => {
      reject(
        new ApiError(
          'La connexion a été interrompue pendant l’envoi de la vidéo.',
          0,
          'upload_network_error',
        ),
      )
    }

    xhr.onabort = () => {
      reject(new ApiError('L’envoi de la vidéo a été annulé.', 0, 'upload_aborted'))
    }

    xhr.onload = () => {
      let payload: unknown = null
      try {
        payload = JSON.parse(xhr.responseText || '{}')
      } catch {
        payload = null
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(payload as TranscriptionSummary)
        return
      }
      const errorPayload = payload as ApiErrorPayload | null
      reject(
        new ApiError(
          errorPayload?.error?.message ?? `L’envoi a échoué (code ${xhr.status}).`,
          xhr.status,
          errorPayload?.error?.code ?? 'upload_error',
          errorPayload?.error?.details ?? {},
        ),
      )
    }

    const form = new FormData()
    form.append('vocabulary', vocabulary)
    if (folderId) form.append('folder_id', folderId)
    form.append('file', file, file.name)
    xhr.send(form)
  })
}

export function websocketUrl(id: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}/ws/transcriptions/${encodeURIComponent(id)}`
}

export function getAiSettings(): Promise<AiSettings> {
  return request<AiSettings>('/api/ai/settings')
}

function profilePath(id: string, path = ''): string {
  return `/api/ai/profiles/${encodeURIComponent(id)}${path}`
}

/** Creates a profile when no identifier is given. */
export function saveAiProfile(id: string | null, profile: AiProfileInput): Promise<AiSettings> {
  return request<AiSettings>(id ? profilePath(id) : '/api/ai/profiles', {
    method: id ? 'PUT' : 'POST',
    body: JSON.stringify(profile),
  })
}

export function duplicateAiProfile(id: string): Promise<AiSettings> {
  return request<AiSettings>(profilePath(id, '/duplicate'), { method: 'POST', body: '{}' })
}

export function activateAiProfile(id: string, confirmed: boolean): Promise<AiSettings> {
  return request<AiSettings>(profilePath(id, '/activate'), {
    method: 'POST',
    body: JSON.stringify({ confirm_external: confirmed }),
  })
}

export function deleteAiProfile(id: string): Promise<AiSettings> {
  return request<AiSettings>(profilePath(id), { method: 'DELETE' })
}

export function assignAiMode(
  mode: AiMode,
  choice: AiModeChoice,
  confirmed: boolean,
): Promise<AiSettings> {
  return request<AiSettings>(`/api/ai/modes/${mode}`, {
    method: 'PUT',
    body: JSON.stringify({ ...choice, confirm_external: confirmed }),
  })
}

/** Without a key, the server uses the one saved for this profile, if the origin is the same. */
export function testAiConnection(
  profile: string | null,
  connection: AiConnectionInput,
): Promise<AiTestResult> {
  return request<AiTestResult>('/api/ai/test', {
    method: 'POST',
    body: JSON.stringify({ ...connection, profile }),
  })
}

/** Models of a server which is not saved yet, with the same rule for the key. */
export function listAiModels(
  profile: string | null,
  connection: AiConnectionInput,
  signal: AbortSignal,
): Promise<AiModelList> {
  return request<AiModelList>('/api/ai/models', {
    method: 'POST',
    body: JSON.stringify({ ...connection, profile }),
    signal,
  })
}

function aiPath(id: string, path = ''): string {
  return `/api/transcriptions/${encodeURIComponent(id)}/ai${path}`
}

/** Every AI command carries a JSON body: the server refuses anything else. */
function aiPost<T>(id: string, path: string, body: object = {}): Promise<T> {
  return request<T>(aiPath(id, path), { method: 'POST', body: JSON.stringify(body) })
}

export function getAiState(id: string): Promise<AiState> {
  return request<AiState>(aiPath(id))
}

export function generateSummary(id: string): Promise<AiJob> {
  return aiPost<AiJob>(id, '/summary')
}

export function generateActions(
  id: string,
  existing: 'ask' | 'keep' | 'replace',
): Promise<AiJob> {
  return aiPost<AiJob>(id, '/actions', { existing })
}

export function addAiItem(
  id: string,
  item: AiItemChanges & Pick<AiItem, 'kind'> & { start?: number },
): Promise<AiItem> {
  return aiPost<AiItem>(id, '/items', item)
}

export function updateAiItem(id: string, itemId: string, changes: AiItemChanges): Promise<AiItem> {
  return request<AiItem>(aiPath(id, `/items/${encodeURIComponent(itemId)}`), {
    method: 'PATCH',
    body: JSON.stringify(changes),
  })
}

export function deleteAiItem(id: string, itemId: string): Promise<void> {
  return request<void>(aiPath(id, `/items/${encodeURIComponent(itemId)}`), { method: 'DELETE' })
}

type Terms = Pick<AiCorrection, 'old' | 'new'>

export function previewAiCorrection(id: string, terms: Terms): Promise<AiCorrectionPreview> {
  return aiPost<AiCorrectionPreview>(id, '/corrections/preview', terms)
}

export function addAiCorrection(id: string, terms: Terms): Promise<AiCorrection> {
  return aiPost<AiCorrection>(id, '/corrections', terms)
}

export function undoAiCorrection(id: string, correction: number): Promise<void> {
  return request<void>(aiPath(id, `/corrections/${correction}`), { method: 'DELETE' })
}

export function cancelAiJob(id: string, jobId: string): Promise<AiJob> {
  return aiPost<AiJob>(id, `/jobs/${encodeURIComponent(jobId)}/cancel`)
}

function chatPath(chatId: string): string {
  return `/chats/${encodeURIComponent(chatId)}`
}

export function getAiChat(id: string, chatId: string): Promise<AiChat> {
  return request<AiChat>(aiPath(id, chatPath(chatId)))
}

/** Starts a conversation when no identifier is given. */
export function askAi(id: string, chatId: string | null, content: string): Promise<AiChat> {
  return aiPost<AiChat>(id, chatId ? `${chatPath(chatId)}/messages` : '/chats', { content })
}

export function stopAiAnswer(id: string, chatId: string): Promise<AiChat> {
  return aiPost<AiChat>(id, `${chatPath(chatId)}/stop`)
}

export function retryAiAnswer(id: string, chatId: string): Promise<AiChat> {
  return aiPost<AiChat>(id, `${chatPath(chatId)}/retry`)
}

export function renameAiChat(id: string, chatId: string, title: string): Promise<AiChatSummary> {
  return request<AiChatSummary>(aiPath(id, chatPath(chatId)), {
    method: 'PATCH',
    body: JSON.stringify({ title }),
  })
}

export function deleteAiChat(id: string, chatId: string): Promise<void> {
  return request<void>(aiPath(id, chatPath(chatId)), { method: 'DELETE' })
}

export function aiWebsocketUrl(id: string): string {
  return `${websocketUrl(id)}/ai`
}

function voicesRequest(id: string, path = '', method = 'GET', body?: object): Promise<VoicesState> {
  return request<VoicesState>(`/api/transcriptions/${encodeURIComponent(id)}/voices${path}`, {
    method,
    body: body && JSON.stringify(body),
  })
}

export function getVoices(id: string): Promise<VoicesState> {
  return voicesRequest(id)
}

/** `replace`: the user was warned that merges and corrections may be lost. */
export function separateVoices(
  id: string,
  people: number | null,
  replace: boolean,
): Promise<VoicesState> {
  return voicesRequest(id, '', 'POST', { people, replace })
}

export function cancelVoices(id: string): Promise<VoicesState> {
  return voicesRequest(id, '/cancel', 'POST', {})
}

/** `merge`: the user was told that this name is the one of another voice. */
export function nameVoice(
  id: string,
  person: number,
  name: string,
  merge: boolean,
): Promise<VoicesState> {
  return voicesRequest(id, `/people/${person}/name`, 'PUT', { name, merge })
}

/** Without another person, takes the voice back. */
export function linkVoice(id: string, voice: number, person: number | null): Promise<VoicesState> {
  return voicesRequest(id, `/people/${voice}/same-as`, 'PUT', { person })
}

export function namePassage(
  id: string,
  passage: VoicePassage,
  name: string,
  scope: 'passage' | 'voice',
  merge: boolean,
): Promise<VoicesState> {
  return voicesRequest(id, '/passages', 'PUT', { ...passage, name, scope, merge })
}

export function resetPassage(id: string, passage: VoicePassage): Promise<VoicesState> {
  return voicesRequest(id, '/passages/reset', 'POST', passage)
}

export function listFolders(): Promise<Folder[]> {
  return request<Folder[]>('/api/folders')
}

function folderPath(id: string, path = ''): string {
  return `/api/folders/${encodeURIComponent(id)}${path}`
}

export function createFolder(name: string): Promise<Folder[]> {
  return request<Folder[]>('/api/folders', { method: 'POST', body: JSON.stringify({ name }) })
}

export function renameFolder(id: string, name: string): Promise<Folder[]> {
  return request<Folder[]>(folderPath(id), { method: 'PATCH', body: JSON.stringify({ name }) })
}

export function deleteFolder(id: string): Promise<Folder[]> {
  return request<Folder[]>(folderPath(id), { method: 'DELETE' })
}

/** Without a profile, the folder is unlinked and its copies leave the base. */
export function linkFolder(id: string, link: FolderLink): Promise<Folder[]> {
  return request<Folder[]>(folderPath(id, '/knowledge'), {
    method: 'PUT',
    body: JSON.stringify(link),
  })
}

export function setFolderSkul(id: string, skul: FolderSkul): Promise<Folder[]> {
  return request<Folder[]>(folderPath(id, '/skul'), { method: 'PUT', body: JSON.stringify(skul) })
}

/** Address of Skul and of Transcribe; the token is write-only. */
export function getSkul(): Promise<SkulSettings> {
  return request<SkulSettings>('/api/skul')
}

export function saveSkul(settings: SkulSettingsIn): Promise<SkulSettings> {
  return request<SkulSettings>('/api/skul', { method: 'PUT', body: JSON.stringify(settings) })
}

export function testSkul(): Promise<{ ok: boolean; rules: number }> {
  return request('/api/skul/test', { method: 'POST', body: '{}' })
}

export function sendFolder(id: string): Promise<Folder[]> {
  return request<Folder[]>(folderPath(id, '/send'), { method: 'POST', body: '{}' })
}

/** Bases and models of the Open WebUI of a saved profile, read with its key. */
export function getOpenWebUI(profileId: string): Promise<OpenWebUIChoices> {
  return request<OpenWebUIChoices>(`/api/openwebui/${encodeURIComponent(profileId)}`)
}

export function createOpenWebUIBase(profileId: string, name: string): Promise<OpenWebUIBase> {
  return request<OpenWebUIBase>(`/api/openwebui/${encodeURIComponent(profileId)}/bases`, {
    method: 'POST',
    body: JSON.stringify({ name }),
  })
}

function knowledgePath(id: string, path = ''): string {
  return `/api/transcriptions/${encodeURIComponent(id)}${path}`
}

export function moveTranscription(id: string, folderId: string | null): Promise<TranscriptionKnowledge> {
  return request<TranscriptionKnowledge>(knowledgePath(id, '/folder'), {
    method: 'PUT',
    body: JSON.stringify({ folder_id: folderId }),
  })
}

export function getKnowledge(id: string): Promise<TranscriptionKnowledge> {
  return request<TranscriptionKnowledge>(knowledgePath(id, '/knowledge'))
}

export function sendKnowledge(id: string): Promise<TranscriptionKnowledge> {
  return request<TranscriptionKnowledge>(knowledgePath(id, '/knowledge/send'), {
    method: 'POST',
    body: '{}',
  })
}
