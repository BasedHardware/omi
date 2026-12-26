import { DatabaseSync } from 'node:sqlite'
import { beforeEach, describe, expect, it } from 'vitest'
import {
  recoverInterruptedPostOn,
  updateConversationSyncOn,
  type ConversationOutboxDb
} from './conversationOutbox'
import { markBeingSent, stoppedSending } from './uploadGate'

type Row = { id: string; syncState: string; syncAttempts: number; syncError: string | null }
let db: DatabaseSync & ConversationOutboxDb
const stored = (): Row =>
  ({
    ...db
      .prepare(
        `SELECT id, sync_state AS syncState, sync_attempts AS syncAttempts, sync_error AS syncError
           FROM local_conversation`
      )
      .get()
  }) as Row
const add = (state: string, attempts: number): void => {
  db.prepare('INSERT INTO local_conversation VALUES (?, ?, ?, NULL, NULL)').run(
    'a',
    state,
    attempts
  )
}

beforeEach(() => {
  db = new DatabaseSync(':memory:') as DatabaseSync & ConversationOutboxDb
  db.exec(`CREATE TABLE local_conversation (id TEXT PRIMARY KEY, sync_state TEXT,
    sync_attempts INTEGER, sync_error TEXT, cloud_id TEXT)`)
})

describe('a recording left posting', () => {
  it('becomes unconfirmed when it is read, and keeps its count', () => {
    add('posting', 40)
    expect(recoverInterruptedPostOn(db, stored())).toMatchObject({ syncState: 'unconfirmed' })
    expect(stored()).toMatchObject({ syncState: 'unconfirmed', syncAttempts: 40 })
  })

  it('stays posting while a window is sending it', () => {
    add('posting', 40)
    markBeingSent('a', 1)
    expect(recoverInterruptedPostOn(db, stored())).toMatchObject({ syncState: 'posting' })
    expect(stored().syncState).toBe('posting')
    stoppedSending('a', 1)
    expect(recoverInterruptedPostOn(db, stored())).toMatchObject({ syncState: 'unconfirmed' })
  })
})

describe('counting a failed cloud check', () => {
  const failedCheck = (attempts: 'add' | 'restart'): void =>
    updateConversationSyncOn(db, 'a', {
      syncState: 'unconfirmed',
      onlyFrom: 'unconfirmed',
      attempts
    })

  it('is stored, and Retry starts it again', () => {
    add('unconfirmed', 10)
    failedCheck('add')
    expect(stored()).toMatchObject({ syncState: 'unconfirmed', syncAttempts: 11 })
    failedCheck('restart')
    expect(stored().syncAttempts).toBe(1)
  })

  it.each(['done', 'posting'])('changes nothing once the row is %s', (state) => {
    add(state, 10)
    failedCheck('add')
    expect(stored()).toMatchObject({ syncState: state, syncAttempts: 10 })
  })
})
