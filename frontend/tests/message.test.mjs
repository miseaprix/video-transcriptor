import assert from 'node:assert/strict'
import test from 'node:test'

import { availableParts, messageText, ownerName, splitOwners } from '../src/lib/message.ts'

const item = (values) => ({
  kind: 'action', owner: null, proposed_owner: null, due: null, start: 65, done: false, ...values,
})
const state = {
  summary: {
    content: {
      context: 'Point\nhebdomadaire.',
      key_points: [{ text: 'Budget <b>validé</b>.', start: 12 }],
      topics: [{ title: 'Budget', summary: 'Il est voté.', references: [{ start: 3 }] }],
      people: [],
    },
  },
  items: [
    item({ text: 'Envoyer le devis', owner: 'Alice, Bruno', due: 'vendredi' }),
    item({ text: 'Relire', proposed_owner: 'Chloé', done: true }),
    item({ text: 'Réserver', due: 'lundi' }),
    item({ kind: 'decision', text: 'Budget voté', owner: 'Alice' }),
  ],
}

test('tout, sans horodatage', () => {
  assert.equal(
    messageText('Réunion', state, 'all'),
    `Réunion

COMPTE-RENDU

Contexte
Point hebdomadaire.

Points clés
• Budget <b>validé</b>.

Par thème
• Budget : Il est voté.

ACTIONS
• Envoyer le devis — Alice, Bruno — vendredi
• Relire — Chloé (à confirmer) (terminée)
• Réserver — lundi

DÉCISIONS
• Budget voté — Alice`,
  )
})

test('une seule partie', () => {
  assert.ok(!messageText('R', state, 'summary').includes('ACTIONS'))
  assert.ok(!messageText('R', state, 'actions').includes('COMPTE-RENDU'))
  assert.deepEqual(availableParts(state), ['summary', 'actions', 'all'])
  assert.deepEqual(availableParts({ ...state, summary: null }), ['actions'])
  assert.deepEqual(availableParts({ summary: null, items: [] }), [])
})

test('plusieurs responsables', () => {
  assert.deepEqual(splitOwners(' Alice ,, Bruno'), ['Alice', 'Bruno'])
  assert.deepEqual(splitOwners(null), [])
  assert.equal(ownerName('Dupont, Jean'), 'Dupont Jean')
})
