import assert from 'node:assert/strict'
import test from 'node:test'

import { encoderLabel, entrySummary, outcome, seconds } from '../src/lib/history.ts'

const entry = (values) => ({
  id: 1, kind: 'processing', number: 1, trigger: 'created', status: 'completed', stage: 'completed',
  error_code: null, error_message: null, started_at: '2026-12-25T16:28:00Z', finished_at: null,
  seconds: null, stages: [], files: {}, engine: null, model: null, encoder: null, reconstructed: false,
  ...values,
})

test('le résumé d’une tentative dit où et pourquoi elle a échoué', () => {
  const failed = entry({
    number: 2, status: 'failed', stage: 'receiving',
    error_message: 'YouTube demande une vérification anti-robot.',
  })
  assert.match(
    entrySummary(failed, true),
    /^Tentative 2 · 25 déc\. \d\d:28 · échec au téléchargement · YouTube demande une vérification anti-robot\.$/,
  )
  assert.equal(outcome(failed, false), 'échec à la réception')
  assert.equal(outcome(entry({}), false), 'réussie')
  assert.equal(outcome(entry({ status: 'interrupted', stage: 'transcribing' }), false), 'interrompue à la transcription')
  assert.equal(outcome(entry({ kind: 'summary', status: 'cancelled' }), false), 'annulé')
  assert.match(entrySummary(entry({ kind: 'summary' }), false), /^Compte-rendu 1 · .* · généré$/)
})

test('durées et encodeur', () => {
  assert.equal(seconds(0.4), '< 1 s')
  assert.equal(seconds(42), '42 s')
  assert.equal(seconds(125), '2 min 05')
  assert.equal(seconds(3700), '1 h 01')
  assert.equal(encoderLabel(entry({ encoder: 'h264_nvenc' })), 'NVENC (carte graphique)')
  assert.equal(encoderLabel(entry({ files: { playback: 'made' } })), 'copie sans réencodage')
  assert.equal(encoderLabel(entry({ files: { playback: 'source' } })), null)
})
