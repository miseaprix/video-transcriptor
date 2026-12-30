/** Waveform under the player: pure computations, kept apart to be tested without a browser. */

/** Shortest stretch shown at full zoom, in seconds. */
export const MIN_VISIBLE_SECONDS = 8

/** Loudest peak of each of `columns` columns over [start, start + visible[, between 0 and 1. */
export function columnPeaks(
  peaks: Uint8Array,
  perSecond: number,
  start: number,
  visible: number,
  columns: number,
): Float32Array {
  const out = new Float32Array(Math.max(0, columns))
  if (!peaks.length || visible <= 0) return out
  const step = (visible * perSecond) / columns
  for (let column = 0; column < columns; column += 1) {
    const from = Math.floor(start * perSecond + column * step)
    // At strong zoom a peak is wider than a column: it is shown in each one it covers.
    const to = Math.max(from + 1, Math.floor(start * perSecond + (column + 1) * step))
    let loudest = 0
    for (let index = Math.max(0, from); index < Math.min(peaks.length, to); index += 1) {
      if (peaks[index] > loudest) loudest = peaks[index]
    }
    out[column] = loudest / 255
  }
  return out
}

/** Highest zoom of a recording: never less than MIN_VISIBLE_SECONDS on screen. */
export function maxZoom(duration: number): number {
  return Math.max(1, duration / MIN_VISIBLE_SECONDS)
}

/** Start of the shown stretch, kept inside the recording. */
export function clampStart(start: number, visible: number, duration: number): number {
  return Math.min(Math.max(0, start), Math.max(0, duration - visible))
}

/** Start of the shown stretch once the zoom changes, keeping `anchor` at the same place. */
export function zoomAround(
  start: number,
  visible: number,
  nextVisible: number,
  anchor: number,
  duration: number,
): number {
  const ratio = visible > 0 ? (anchor - start) / visible : 0
  return clampStart(anchor - ratio * nextVisible, nextVisible, duration)
}

/** The stretch to show so that `time` stays on screen while it plays: page by page. */
export function follow(start: number, visible: number, time: number, duration: number): number {
  if (time >= start && time < start + visible) return start
  return clampStart(time - visible * 0.1, visible, duration)
}

/** Index of the segment heard at `time`, or -1. */
export function segmentAt(segments: Array<{ start: number; end: number }>, time: number): number {
  return segments.findIndex((segment) => time >= segment.start && time < segment.end)
}
