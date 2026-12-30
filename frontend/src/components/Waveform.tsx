import { useCallback, useEffect, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent, RefObject } from 'react'
import { Pause, Play, ZoomIn, ZoomOut } from 'lucide-react'

import { formatClock } from '../lib/format'
import { useTheme } from '../lib/theme'
import type { TranscriptSegment } from '../lib/types'
import {
  clampStart,
  columnPeaks,
  follow,
  maxZoom,
  segmentAt,
  zoomAround,
} from '../lib/waveform'

const HEIGHT = 88
/** Band of the segments, above the wave: a click there goes to the start of the segment. */
const STRIP = 10

interface Peaks {
  data: Uint8Array
  perSecond: number
}

function cssColor(name: string, alpha = 1): string {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return `rgb(${value || '128 128 128'} / ${alpha})`
}

/** The sound of the recording drawn under the player, synchronised with it. */
export function Waveform({
  peaksUrl,
  mediaRef,
  duration: knownDuration,
  segments,
  onSeek,
}: {
  peaksUrl: string
  mediaRef: RefObject<HTMLMediaElement | null>
  duration: number | null
  segments: TranscriptSegment[]
  onSeek: (seconds: number) => void
}) {
  const { theme } = useTheme()
  const boxRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const [peaks, setPeaks] = useState<Peaks | 'error' | null>(null)
  const [width, setWidth] = useState(0)
  const [time, setTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [mediaDuration, setMediaDuration] = useState(0)
  const [zoom, setZoom] = useState(1)
  const [start, setStart] = useState(0)

  const duration = knownDuration || mediaDuration
  const visible = duration / zoom

  useEffect(() => {
    const controller = new AbortController()
    setPeaks(null)
    fetch(peaksUrl, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(String(response.status))
        const perSecond = Number(response.headers.get('X-Peaks-Per-Second')) || 25
        setPeaks({ data: new Uint8Array(await response.arrayBuffer()), perSecond })
      })
      .catch(() => {
        if (!controller.signal.aborted) setPeaks('error')
      })
    return () => controller.abort()
  }, [peaksUrl])

  useEffect(() => {
    const box = boxRef.current
    if (!box) return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)))
    observer.observe(box)
    return () => observer.disconnect()
  }, [])

  // The player is the reference: its events, and each frame while it plays.
  useEffect(() => {
    const media = mediaRef.current
    if (!media) return
    let frame = 0
    const tick = () => {
      setTime(media.currentTime)
      frame = requestAnimationFrame(tick)
    }
    const sync = () => {
      setTime(media.currentTime)
      setPlaying(!media.paused)
      if (Number.isFinite(media.duration)) setMediaDuration(media.duration)
      cancelAnimationFrame(frame)
      if (!media.paused) frame = requestAnimationFrame(tick)
    }
    const events = ['play', 'pause', 'seeked', 'timeupdate', 'loadedmetadata', 'ended']
    events.forEach((name) => media.addEventListener(name, sync))
    sync()
    return () => {
      cancelAnimationFrame(frame)
      events.forEach((name) => media.removeEventListener(name, sync))
    }
  }, [mediaRef, peaksUrl])

  // While it plays, the shown stretch follows, page by page.
  useEffect(() => {
    if (playing && zoom > 1) setStart((current) => follow(current, visible, time, duration))
  }, [playing, time, zoom, visible, duration])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas || !width) return
    // In the next frame: the class of a new theme is then in place.
    const frame = requestAnimationFrame(() => {
      const ratio = window.devicePixelRatio || 1
      canvas.width = width * ratio
      canvas.height = HEIGHT * ratio
      const context = canvas.getContext('2d')
      if (!context) return
      context.setTransform(ratio, 0, 0, ratio, 0, 0)
      context.clearRect(0, 0, width, HEIGHT)
      if (!duration) return
      const toX = (seconds: number) => ((seconds - start) / visible) * width

      const active = segmentAt(segments, time)
      segments.forEach((segment, index) => {
        if (segment.end < start || segment.start > start + visible) return
        const x = toX(segment.start)
        const w = Math.max(1, toX(segment.end) - x - 1)
        context.fillStyle =
          index === active
            ? cssColor('--brand-rgb')
            : cssColor('--ink-faint-rgb', index % 2 ? 0.45 : 0.25)
        context.fillRect(x, 2, w, STRIP - 5)
      })

      if (peaks && peaks !== 'error') {
        const columns = columnPeaks(peaks.data, peaks.perSecond, start, visible, width)
        const middle = STRIP + (HEIGHT - STRIP) / 2
        const half = (HEIGHT - STRIP) / 2 - 2
        const played = toX(time)
        const before = cssColor('--brand-rgb')
        const after = cssColor('--ink-faint-rgb', 0.7)
        columns.forEach((peak, x) => {
          const h = Math.max(0.5, peak * half)
          context.fillStyle = x < played ? before : after
          context.fillRect(x, middle - h, 1, h * 2)
        })
      }

      const cursor = toX(time)
      if (cursor >= 0 && cursor <= width) {
        context.fillStyle = cssColor('--ink-rgb')
        context.fillRect(Math.round(cursor) - 1, 0, 2, HEIGHT)
      }
    })
    return () => cancelAnimationFrame(frame)
  }, [peaks, width, time, start, visible, duration, segments, theme])

  const seek = useCallback(
    (seconds: number) => onSeek(Math.min(Math.max(0, seconds), duration || seconds)),
    [onSeek, duration],
  )

  const togglePlay = () => {
    const media = mediaRef.current
    if (!media) return
    if (media.paused) void media.play().catch(() => undefined)
    else media.pause()
  }

  const changeZoom = useCallback(
    (factor: number, anchor?: number) => {
      if (!duration) return
      const next = Math.min(Math.max(1, zoom * factor), maxZoom(duration))
      const nextVisible = duration / next
      setStart(zoomAround(start, visible, nextVisible, anchor ?? time, duration))
      setZoom(next)
    },
    [duration, zoom, start, visible, time],
  )

  const timeAt = (clientX: number) => {
    const box = boxRef.current?.getBoundingClientRect()
    if (!box || !box.width) return 0
    return start + ((clientX - box.left) / box.width) * visible
  }

  const dragging = useRef(false)
  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (!duration) return
    const at = timeAt(event.clientX)
    const box = boxRef.current?.getBoundingClientRect()
    const index = box && event.clientY - box.top < STRIP + 2 ? segmentAt(segments, at) : -1
    seek(index >= 0 ? segments[index].start : at)
    dragging.current = true
    event.currentTarget.setPointerCapture(event.pointerId)
  }
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    if (dragging.current) seek(timeAt(event.clientX))
  }
  const onPointerUp = () => {
    dragging.current = false
  }

  // Ctrl/⌘ + wheel (or a pinch) zooms where the pointer is; a sideways wheel scrolls.
  // Native listener: React's is passive and could not keep the page from scrolling.
  const wheel = useRef({ changeZoom, timeAt, visible, duration, width })
  wheel.current = { changeZoom, timeAt, visible, duration, width }
  useEffect(() => {
    const box = boxRef.current
    if (!box) return
    const onWheel = (event: WheelEvent) => {
      const current = wheel.current
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault()
        current.changeZoom(event.deltaY < 0 ? 1.25 : 0.8, current.timeAt(event.clientX))
      } else if (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY)) {
        event.preventDefault()
        const delta = (event.shiftKey ? event.deltaY : event.deltaX) || event.deltaX
        const seconds = (delta / (current.width || 1)) * current.visible
        setStart((value) => clampStart(value + seconds, current.visible, current.duration))
      }
    }
    box.addEventListener('wheel', onWheel, { passive: false })
    return () => box.removeEventListener('wheel', onWheel)
  }, [])

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const moves: Record<string, number> = {
      ArrowLeft: event.shiftKey ? -1 : -5,
      ArrowRight: event.shiftKey ? 1 : 5,
      PageUp: -visible,
      PageDown: visible,
    }
    if (event.key in moves) seek(time + moves[event.key])
    else if (event.key === 'Home') seek(0)
    else if (event.key === 'End') seek(duration)
    else if (event.key === ' ' || event.key === 'k') togglePlay()
    else if (event.key === '+' || event.key === '=') changeZoom(2)
    else if (event.key === '-') changeZoom(0.5)
    else return
    event.preventDefault()
  }

  const canZoomIn = Boolean(duration) && zoom < maxZoom(duration)
  const iconButton =
    'grid size-8 shrink-0 place-items-center rounded-lg text-ink-soft transition hover:bg-surface-muted hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand disabled:pointer-events-none disabled:opacity-40'

  return (
    <section aria-label="Piste audio" className="surface p-3">
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={togglePlay}
          aria-label={playing ? 'Pause' : 'Lecture'}
          title={playing ? 'Pause (espace)' : 'Lecture (espace)'}
          className="grid size-8 shrink-0 place-items-center rounded-lg bg-brand text-white transition hover:bg-brand-600 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
        >
          {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
        </button>
        <p className="ml-1 font-mono text-[11px] tabular-nums text-ink-soft">
          {formatClock(time)} <span className="text-ink-faint">/ {formatClock(duration)}</span>
        </p>
        <div className="ml-auto flex items-center gap-0.5">
          <button
            type="button"
            onClick={() => changeZoom(0.5)}
            disabled={zoom <= 1}
            aria-label="Zoom arrière"
            title="Zoom arrière (−)"
            className={iconButton}
          >
            <ZoomOut className="size-4" />
          </button>
          <span className="w-10 text-center font-mono text-[10.5px] tabular-nums text-ink-muted" aria-live="polite">
            ×{zoom < 10 ? zoom.toFixed(1).replace('.0', '') : Math.round(zoom)}
          </span>
          <button
            type="button"
            onClick={() => changeZoom(2)}
            disabled={!canZoomIn}
            aria-label="Zoom avant"
            title="Zoom avant (+, ou Ctrl/⌘ + molette)"
            className={iconButton}
          >
            <ZoomIn className="size-4" />
          </button>
        </div>
      </div>

      <div
        ref={boxRef}
        role="slider"
        tabIndex={0}
        aria-label="Position de lecture"
        aria-valuemin={0}
        aria-valuemax={Math.round(duration)}
        aria-valuenow={Math.round(time)}
        aria-valuetext={`${formatClock(time)} sur ${formatClock(duration)}`}
        onKeyDown={onKeyDown}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        className="relative mt-2 cursor-pointer touch-none select-none overflow-hidden rounded-lg bg-surface-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand"
        style={{ height: HEIGHT }}
      >
        <canvas ref={canvasRef} aria-hidden className="absolute inset-0 size-full" />
        {peaks === null || peaks === 'error' ? (
          <p className="absolute inset-0 grid place-items-center text-[11px] text-ink-muted">
            {peaks === null ? 'Calcul de la forme d’onde…' : 'Forme d’onde indisponible.'}
          </p>
        ) : null}
      </div>

      {zoom > 1 ? (
        <input
          type="range"
          aria-label="Faire défiler la piste"
          min={0}
          max={Math.max(0, duration - visible)}
          step="any"
          value={start}
          onChange={(event) => setStart(clampStart(Number(event.target.value), visible, duration))}
          className="mt-2 w-full accent-brand"
        />
      ) : null}
    </section>
  )
}
