import type { RefObject } from 'react'
import { AudioLines, Film } from 'lucide-react'

import type { TranscriptionDetail } from '../lib/types'

export function VideoPlayer({
  transcription,
  mediaRef,
  onTimeUpdate,
}: {
  transcription: TranscriptionDetail
  mediaRef: RefObject<HTMLMediaElement | null>
  onTimeUpdate: (seconds: number) => void
}) {
  if (!transcription.media_url) {
    return (
      <div className="grid aspect-video place-items-center rounded-2xl border border-line bg-surface-muted text-center">
        <div>
          <Film className="mx-auto size-7 text-ink-faint" />
          <p className="mt-2 text-[12px] font-medium text-ink-muted">
            Le lecteur n’est pas encore disponible.
          </p>
        </div>
      </div>
    )
  }

  if (!transcription.has_video) {
    return (
      <div className="relative overflow-hidden rounded-2xl border border-line-strong bg-[linear-gradient(135deg,#17172D_0%,#292847_60%,#3D3A72_100%)] p-6 shadow-[0_24px_48px_-30px_rgba(23,23,45,0.65)]">
        <div className="soft-grid absolute inset-0 opacity-10" />
        {/* Played from the waveform below (Waveform), which is the player of a sound alone. */}
        <div className="relative flex items-center gap-4">
          <span className="grid size-12 shrink-0 place-items-center rounded-2xl bg-surface/10 text-white ring-1 ring-line/60/15">
            <AudioLines className="size-5" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-white/50">
              Piste audio
            </p>
            <p className="mt-0.5 truncate text-[13px] font-semibold text-white">
              {transcription.title}
            </p>
          </div>
        </div>
        {transcription.source === 'youtube' ? (
          // Same text as AUDIO_ONLY_NOTICE in backend/app/services/pipeline.py.
          <p role="status" className="relative mt-4 rounded-xl bg-surface/10 px-3 py-2 text-[12px] font-medium text-white">
            Vidéo indisponible depuis YouTube, transcription faite à partir du son
          </p>
        ) : null}
        <audio
          ref={(element) => {
            mediaRef.current = element
          }}
          src={transcription.media_url}
          preload="metadata"
          onTimeUpdate={(event) => onTimeUpdate(event.currentTarget.currentTime)}
          className="hidden"
        >
          Votre navigateur ne prend pas en charge la lecture audio.
        </audio>
      </div>
    )
  }

  return (
    <div className="group relative overflow-hidden rounded-2xl border border-line-strong bg-[#0D0D17] shadow-[0_24px_48px_-28px_rgba(23,23,45,0.6)]">
      <video
        ref={(element) => {
          mediaRef.current = element
        }}
        src={transcription.media_url}
        poster={transcription.thumbnail_url ?? undefined}
        controls
        playsInline
        preload="metadata"
        onTimeUpdate={(event) => onTimeUpdate(event.currentTarget.currentTime)}
        className="aspect-video w-full bg-[#0D0D17] object-contain"
      >
        Votre navigateur ne prend pas en charge la lecture vidéo.
      </video>
    </div>
  )
}
