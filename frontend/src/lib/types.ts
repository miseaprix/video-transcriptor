export type TranscriptionStatus = 'queued' | 'processing' | 'completed' | 'failed'
export type TranscriptionSource = 'upload' | 'youtube'

export type PipelineStage =
  | 'queued'
  | 'receiving'
  | 'verifying'
  | 'preparing_audio'
  | 'transcribing'
  | 'saving'
  | 'completed'
  | 'failed'

export interface StageEvent {
  stage: string
  status: 'running' | 'done' | 'failed' | 'info'
  at: string
  message?: string | null
}

export interface HistoryStage {
  stage: string
  status: string
  started_at: string | null
  finished_at: string | null
  seconds: number | null
  message: string | null
}

/** One entry of the history: a processing attempt ("processing") or a report ("summary"). */
export interface HistoryEntry {
  id: number
  kind: 'processing' | 'summary' | string
  number: number
  trigger: string | null
  status: 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted' | string
  stage: string | null
  error_code: string | null
  error_message: string | null
  started_at: string
  finished_at: string | null
  seconds: number | null
  stages: HistoryStage[]
  files: Record<string, string>
  engine: string | null
  model: string | null
  encoder: string | null
  reconstructed: boolean
}

export interface TranscriptSegment {
  index: number
  start: number
  end: number
  text: string
  words?: Array<{
    word: string
    start: number
    end: number
    probability?: number | null
  }> | null
}

export interface TranscriptionSummary {
  id: string
  title: string
  original_filename: string | null
  source: TranscriptionSource
  source_url: string | null
  status: TranscriptionStatus
  stage: PipelineStage
  progress: number
  error_message: string | null
  stage_events: StageEvent[]
  duration_seconds: number | null
  width: number | null
  height: number | null
  file_size: number | null
  has_video: boolean
  has_audio: boolean
  language_code: string | null
  language_probability: number | null
  engine: string | null
  model: string | null
  segment_count: number
  created_at: string
  updated_at: string
  completed_at: string | null
  thumbnail_url: string | null
  media_url: string | null
  download_url: string | null
  txt_url: string | null
  srt_url: string | null
  folder_id: string | null
}

export interface TranscriptionDetail extends TranscriptionSummary {
  transcript_text: string | null
  segments: TranscriptSegment[]
  vocabulary: string[]
  vocabulary_ignored: string[]
  knowledge: KnowledgeState | null
  skul: KnowledgeState | null
}

/** Reports of a folder as notes of Skul. */
export interface FolderSkul {
  enabled: boolean
  domain: string | null
  tags: string[]
  /** Path of an existing page of the vault the notes link to. */
  link: string | null
}

export interface SkulSettings {
  url: string
  public_url: string
  has_token: boolean
  configured: boolean
  domains: string[]
}

export interface SkulSettingsIn {
  url: string
  public_url: string
  token?: string | null
  clear_token?: boolean
}

export interface Folder {
  id: string
  name: string
  profile_id: string | null
  knowledge_id: string | null
  knowledge_name: string | null
  model: string | null
  linked: boolean
  count: number
  sync: { sent: number; pending: number; failed: number }
  skul: FolderSkul
  skul_sync: { sent: number; pending: number; failed: number }
}

/** The copy of a transcription in the Open WebUI base of its folder, or its note in Skul. */
export interface KnowledgeState {
  status: 'pending' | 'sent' | 'failed' | 'archived'
  error_message: string | null
  attempts: number
  sent_at: string | null
  next_attempt_at: string | null
}

export interface TranscriptionKnowledge {
  folder_id: string | null
  knowledge: KnowledgeState | null
  skul: KnowledgeState | null
}

export interface OpenWebUIBase {
  id: string
  name: string
}

export interface OpenWebUIChoices {
  bases: OpenWebUIBase[]
  models: string[]
}

export interface FolderLink {
  profile_id: string | null
  knowledge_id?: string | null
  knowledge_name?: string | null
  model?: string | null
}

/** A document of the folder found by Open WebUI for an answer. */
export interface AiSource {
  title: string
  transcription_id: string | null
  excerpt: string
}

export interface Vocabulary {
  terms: string[]
  max_terms: number
  max_term_length: number
}

export interface TranscriptionList {
  items: TranscriptionSummary[]
  total: number
  limit: number
  offset: number
  local_only: boolean
}

export interface EngineCandidate {
  id: string
  label: string
  available: boolean
  detail: string
}

export interface EngineStatus {
  engine: string
  engine_label: string
  device: string
  available: boolean
  model: string
  compute_type?: string
  model_cached: boolean
  model_status: 'cached' | 'not_cached' | 'downloading' | 'unavailable'
  cache_path?: string | null
  reason: string
  forced?: string
  candidates?: EngineCandidate[]
  local_only: boolean
  last_error?: string | null
}

export interface AppConfig {
  app_name: string
  app_tagline: string
  logo_url: string | null
  colors: {
    primary: string
    secondary: string
    soft: string
    ink: string
  }
  limits: {
    max_file_size_mb: number
    max_file_size_bytes: number
    max_duration_minutes: number
    max_youtube_height: number
  }
  accepted_formats: string[]
  engine: EngineStatus
  ai: AiPrivacy
  local_only: boolean
}

export type AiLocality = 'machine' | 'network' | 'external' | 'unknown'
export type AiProvider = 'ollama' | 'openai'
export type AiMode = 'summary' | 'actions' | 'chat'

export interface AiPrivacy {
  configured: boolean
  /** The least private of the connections in use. */
  locality: AiLocality
  /** Every host used by a mode. */
  hosts: string[]
  /** Those which are not known to be on the private network. */
  outside_hosts: string[]
  /** Host of the chat when its model has its own sources: it may send the text elsewhere. */
  relay_host: string | null
}

export interface AiProfile {
  id: string
  name: string
  provider: AiProvider
  base_url: string
  host: string
  model: string
  context_tokens: number
  keep_alive_seconds: number
  key_saved: boolean
  locality: AiLocality
}

export interface AiModeChoice {
  /** null follows the active profile. */
  profile: string | null
  /** Another model of the server of this profile; null keeps the one of the profile. */
  model: string | null
  context_tokens: number | null
  /** Chat only: the model may complete its answers with its own sources. */
  own_sources: boolean
}

export interface AiSettings {
  configured: boolean
  active: string | null
  profiles: AiProfile[]
  modes: Record<AiMode, AiModeChoice>
  key_dropped: boolean
  /** Modes whose own choice did not survive the change of a profile. */
  modes_reset: AiMode[]
}

export interface AiConnectionInput {
  provider: AiProvider
  base_url: string
  model: string
  context_tokens: number
  api_key?: string
  clear_api_key?: boolean
}

export interface AiProfileInput extends AiConnectionInput {
  name: string
  keep_alive_seconds: number
  confirm_external: boolean
}

export interface AiTestResult {
  message: string
  host: string
  locality: AiLocality
  warnings: string[]
}

export interface AiModel {
  name: string
  max_context: number | null
  /** null: the service does not announce it, the user has to. */
  suggested_context: number | null
}

export interface AiModelList {
  /** false: the service has no model list, the name must be typed. */
  listed: boolean
  models: AiModel[]
}

export interface ApiErrorPayload {
  error?: {
    code?: string
    message?: string
    retryable?: boolean
    details?: Record<string, unknown>
  }
}

export type AiJobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'

export interface AiJob {
  id: string
  kind: AiMode
  target_id: string | null
  status: AiJobStatus
  phase: string
  step: number
  total: number
  model: string
  error_code: string | null
  error_message: string | null
  created_at: string
  finished_at: string | null
}

export interface AiReference {
  segment: number
  start: number
}

export interface AiSummaryContent {
  context: string
  key_points: Array<AiReference & { text: string }>
  /** Missing from the reports saved before this section existed. */
  caveats?: Array<AiReference & { text: string }>
  topics: Array<{ title: string; summary: string; references: AiReference[] }>
  people: Array<AiReference & { name: string; mention: string }>
}

export interface AiDocument<Content> {
  content: Content
  model: string
  parts: number
  generated_at: string
  /** Written before the last change of who speaks. */
  outdated: boolean
}

export interface AiState {
  configured: boolean
  jobs: Partial<Record<AiMode, AiJob>>
  summary: AiDocument<AiSummaryContent> | null
  actions: AiDocument<Record<string, never>> | null
  items: AiItem[]
  corrections: AiCorrection[]
  chats: AiChatSummary[]
}

/** Applied when the report, the actions and the decisions are shown. */
export interface AiCorrection {
  id: number
  old: string
  new: string
}

export interface AiCorrectionPreview {
  count: number
  places: Record<'summary' | AiItem['kind'], number>
  /** The plural or the singular, which is not replaced. */
  others: Array<{ term: string; count: number }>
}

export interface AiChatSummary {
  id: string
  title: string
  updated_at: string
}

export interface AiCitation extends AiReference {
  text: string
}

export interface AiChatMessage {
  id: string
  role: 'user' | 'assistant'
  /** What does not come from the transcript is between ⟦ and ⟧. */
  content: string
  status: 'pending' | 'completed' | 'failed' | 'cancelled'
  citations: AiCitation[]
  sources: AiSource[]
  not_found: boolean
  skipped_messages: number
  model: string | null
  error_message: string | null
  created_at: string
}

export interface AiChat extends AiChatSummary {
  messages: AiChatMessage[]
  job: AiJob | null
}

export interface AiItem {
  id: string
  kind: 'action' | 'decision'
  text: string
  /** Several people are separated by commas. */
  owner: string | null
  /** Named voice which commits to the action in its passage; nothing until the user confirms. */
  proposed_owner: string | null
  /** The name is said with the action, instead of the person committing to it. */
  proposed_by_name: boolean
  due: string | null
  start: number | null
  done: boolean
  modified: boolean
}

export type AiItemChanges = Partial<Pick<AiItem, 'text' | 'owner' | 'due' | 'done'>>

/** Part of a segment said by one person; `first` and `last` are positions of words. */
export interface VoiceLine {
  first: number
  last: number
  person: number
  /** Person according to the audio alone, 0 when unknown. */
  voice: number
  corrected: boolean
  start: number
  text: string
}

export interface Voice {
  id: number
  label: string
  seconds: number
  start: number | null
  extracts: Array<[number, number]>
  linked: boolean
}

export interface VoicePerson {
  id: number
  label: string
  named: boolean
  seconds: number
  short: boolean
  voices: Voice[]
  doubts: string[]
}

export interface VoicesState {
  status: 'idle' | 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
  progress: number
  error_message: string | null
  requested: number | null
  default_people: number
  separated: boolean
  people: VoicePerson[]
  segments: Record<string, VoiceLine[]>
  /** The transcript with who speaks, null without any separated or named voice. */
  text: string | null
}

export interface VoicePassage {
  segment: number
  first: number
  last: number
}
