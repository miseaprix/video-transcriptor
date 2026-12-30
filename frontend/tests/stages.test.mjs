import assert from 'node:assert/strict'
import test from 'node:test'

import { runStartedAt, stageState } from '../src/lib/stages.ts'

const event = (stage, status, at = '2026-12-25T10:00:00Z') => ({ stage, status, at })

test('une étape ratée puis relancée montre sa nouvelle exécution', () => {
  const failed = [event('receiving', 'running'), event('receiving', 'failed')]
  assert.equal(stageState(failed, 'receiving', true), 'failed')
  const relaunched = [...failed, event('queued', 'info', '2026-12-25T11:00:00Z')]
  assert.equal(stageState(relaunched, 'receiving', false), 'pending')
  assert.equal(stageState([...relaunched, event('receiving', 'running')], 'receiving', false), 'running')
  assert.equal(
    stageState([...relaunched, event('receiving', 'running'), event('receiving', 'done')], 'receiving', false),
    'done',
  )
  assert.equal(stageState(relaunched, 'verifying', false), 'pending')
  assert.equal(runStartedAt(relaunched, '2026-12-24T09:00:00Z'), '2026-12-25T11:00:00Z')
  assert.equal(runStartedAt(failed, '2026-12-24T09:00:00Z'), '2026-12-24T09:00:00Z')
})
