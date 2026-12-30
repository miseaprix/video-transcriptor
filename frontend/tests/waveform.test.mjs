import assert from 'node:assert/strict'
import test from 'node:test'

import { clampStart, columnPeaks, follow, maxZoom, segmentAt, zoomAround } from '../src/lib/waveform.ts'

test('chaque colonne garde le pic le plus fort de son intervalle', () => {
  // 4 s à 2 pics par seconde.
  const peaks = new Uint8Array([0, 255, 51, 0, 102, 0, 0, 204])
  assert.deepEqual([...columnPeaks(peaks, 2, 0, 4, 4)].map((v) => Math.round(v * 255)), [255, 51, 102, 204])
  // Zoom fort : un pic couvre plusieurs colonnes.
  assert.deepEqual([...columnPeaks(peaks, 2, 0.5, 1, 4)].map((v) => Math.round(v * 255)), [255, 255, 51, 51])
  // Hors de l'enregistrement : rien.
  assert.deepEqual([...columnPeaks(peaks, 2, 10, 2, 2)], [0, 0])
  assert.equal(columnPeaks(new Uint8Array(), 2, 0, 4, 3).length, 3)
})

test('le zoom et le défilement restent dans l’enregistrement', () => {
  assert.equal(maxZoom(4), 1)
  assert.equal(maxZoom(80), 10)
  assert.equal(clampStart(-3, 10, 60), 0)
  assert.equal(clampStart(55, 10, 60), 50)
  // Le point visé reste au même endroit de l'écran.
  assert.equal(zoomAround(0, 60, 30, 30, 60), 15)
  assert.equal(zoomAround(15, 30, 60, 30, 60), 0)
})

test('la vue suit la lecture page par page', () => {
  assert.equal(follow(10, 10, 15, 100), 10)
  assert.equal(follow(10, 10, 21, 100), 20)
  assert.equal(follow(10, 10, 99, 100), 90)
})

test('le segment entendu est repéré', () => {
  const segments = [{ start: 0, end: 2 }, { start: 3, end: 5 }]
  assert.equal(segmentAt(segments, 1), 0)
  assert.equal(segmentAt(segments, 2.5), -1)
  assert.equal(segmentAt(segments, 4), 1)
})
