import type { HistoryEntry } from './types'

const STAGES: Record<string, { label: string; at: string }> = {
  receiving: { label: 'Réception', at: 'à la réception' },
  verifying: { label: 'Vérification', at: 'à la vérification' },
  preparing_audio: { label: 'Préparation de l’audio', at: 'à la préparation de l’audio' },
  transcribing: { label: 'Transcription', at: 'à la transcription' },
  saving: { label: 'Enregistrement', at: 'à l’enregistrement' },
  completed: { label: 'Terminé', at: 'à la fin' },
}

export function stageLabel(stage: string, youtube: boolean): string {
  if (stage === 'receiving' && youtube) return 'Téléchargement'
  return STAGES[stage]?.label ?? stage
}

function stageAt(stage: string | null, youtube: boolean): string {
  if (!stage) return ''
  if (stage === 'receiving' && youtube) return 'au téléchargement'
  return STAGES[stage]?.at ?? ''
}

export const TRIGGERS: Record<string, string> = {
  created: 'Import',
  retry: 'Relance',
  restart: 'Reprise après redémarrage',
  user: 'Demandé',
}

export const FILES: Record<string, Record<string, string>> = {
  video: { made: 'vidéo téléchargée', reused: 'vidéo réutilisée' },
  playback: {
    made: 'version lisible convertie',
    reused: 'version lisible réutilisée',
    source: 'original lu tel quel',
  },
  audio: { made: 'audio extrait', reused: 'audio réutilisé' },
}

const ENCODERS: Record<string, string> = {
  h264_nvenc: 'NVENC (carte graphique)',
  h264_videotoolbox: 'VideoToolbox (Apple)',
  libx264: 'libx264 (processeur)',
}

export function encoderLabel(entry: HistoryEntry): string | null {
  if (entry.encoder) return ENCODERS[entry.encoder] ?? entry.encoder
  return entry.files.playback === 'made' ? 'copie sans réencodage' : null
}

/** "25 déc. 17:28" */
export function shortDate(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '—'
  const day = new Intl.DateTimeFormat('fr-FR', { day: 'numeric', month: 'short' }).format(date)
  const time = new Intl.DateTimeFormat('fr-FR', { hour: '2-digit', minute: '2-digit' }).format(date)
  return `${day} ${time}`
}

export function seconds(value: number | null): string {
  if (value == null) return ''
  if (value < 1) return '< 1 s'
  const total = Math.round(value)
  const minutes = Math.floor(total / 60)
  if (minutes >= 60) return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, '0')}`
  return minutes ? `${minutes} min ${String(total % 60).padStart(2, '0')}` : `${total} s`
}

export function entryTitle(entry: HistoryEntry): string {
  return `${entry.kind === 'summary' ? 'Compte-rendu' : 'Tentative'} ${entry.number}`
}

export function outcome(entry: HistoryEntry, youtube: boolean): string {
  const summary = entry.kind === 'summary'
  const at = stageAt(entry.stage, youtube)
  switch (entry.status) {
    case 'completed':
      return summary ? 'généré' : 'réussie'
    case 'running':
      return 'en cours'
    case 'failed':
      return summary || !at ? 'échec' : `échec ${at}`
    case 'cancelled':
      return summary ? 'annulé' : 'annulée'
    case 'interrupted': {
      const word = summary ? 'interrompu' : 'interrompue'
      return at && entry.stage !== 'completed' ? `${word} ${at}` : word
    }
    default:
      return entry.status
  }
}

/** "Tentative 2 · 25 déc. 17:28 · échec au téléchargement · YouTube demande une vérification" */
export function entrySummary(entry: HistoryEntry, youtube: boolean): string {
  return [entryTitle(entry), shortDate(entry.started_at), outcome(entry, youtube), entry.error_message]
    .filter(Boolean)
    .join(' · ')
}
