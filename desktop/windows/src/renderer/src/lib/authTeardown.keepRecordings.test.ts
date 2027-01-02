// @vitest-environment jsdom
// An expired session, then another account: what the server does not have must survive, out
// of the next account's sight. Runs the real sign-in guard, account handlers and SQL.
import { DatabaseSync } from 'node:sqlite'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  db: null as unknown as import('node:sqlite').DatabaseSync,
  handlers: new Map<string, (...args: unknown[]) => Promise<void>>(),
  main: {}
}))
vi.mock('electron', () => ({
  ipcMain: { handle: (name: string, fn: never) => void h.handlers.set(name, fn) }
}))
vi.mock('./localAgentMemoryCache', () => ({ clearMemoryCache: () => {} }))
vi.mock('../../../main/ipc/kg', () => ({ withKgGraphCleared: (fn: () => unknown) => fn() }))
vi.mock('../../../main/rewind/paths', () => ({ rewindAccountDir: () => '/nonexistent' }))
vi.mock('../../../main/rewind/captureService', () => ({}))
vi.mock('../../../main/rewind/frameFile', () => ({}))
vi.mock('../../../main/rewind/heldFile', () => ({
  reason: (e: Error) => e.message,
  usableHeldFile: () => null
}))
vi.mock('../../../main/rewind/eraseHistory', () => ({
  finishErase: async () => false,
  eraseHistory: (_uid: string, wipe: () => Promise<void>) => wipe()
}))
// The same calls as in db.ts, which cannot be loaded here (checked in dbWipe.test.ts).
vi.mock('../../../main/ipc/db', () => ({
  allRewindImagePaths: () => [],
  wipeUserData: async (keepFor?: string) =>
    wipeUserDataOn(h.db, keepFor ? () => keepUnsentRecordingsOn(h.db, keepFor) : undefined),
  restoreKeptRecordings: (owner: string) => restoreKeptRecordingsOn(h.db, owner)
}))

import { updateConversationSyncOn } from '../../../main/ipc/conversationOutbox'
import { USER_DATA_TABLES, wipeUserDataOn } from '../../../main/ipc/dbWipe'
import {
  KEPT_RECORDING_SCHEMA,
  keepUnsentRecordingsOn,
  restoreKeptRecordingsOn
} from '../../../main/ipc/keptRecordings'
import { registerRewindAccountHandlers } from '../../../main/rewind/accountIpc'
import { setRewindAccount } from '../../../main/rewind/rewindAccount'
import { reconcileAccountForSignIn, teardownUserData } from './authTeardown'
import { syncConversation } from './sync/outbox'

const call =
  (name: string) =>
  (...args: unknown[]) =>
    h.handlers.get(name)!({ sender: h.main }, ...args)

/** What useAuth does with each signed-in or signed-out session. */
async function session(uid: string | null): Promise<void> {
  await reconcileAccountForSignIn(uid)
  await window.omi.rewindSetAccount(uid)
}
const rows = (table = 'local_conversation'): Record<string, unknown>[] =>
  h.db.prepare(`SELECT * FROM ${table} ORDER BY id`).all().map((r) => ({ ...r }))
const ids = (): unknown[] => rows().map((r) => r.id)
function record(id: string, syncState: string | null, kind = 'recording'): void {
  h.db
    .prepare(
      `INSERT INTO local_conversation
         (id, started_at, ended_at, transcript, created_at, kind, sync_state, segments_json, starred)
       VALUES (?, 1, 2, 'it''s "mine"', 3, ?, ?, '[{"text":"mine"}]', 1)`
    )
    .run(id, kind, syncState)
}

beforeEach(async () => {
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  h.db = new DatabaseSync(':memory:')
  for (const t of USER_DATA_TABLES) {
    if (t !== 'local_conversation') h.db.exec(`CREATE TABLE ${t} (id TEXT)`)
  }
  h.db.exec(`CREATE TABLE local_conversation (
    id TEXT PRIMARY KEY, started_at INTEGER NOT NULL, ended_at INTEGER NOT NULL,
    transcript TEXT NOT NULL, created_at INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'recording',
    messages TEXT, title TEXT, sync_state TEXT, segments_json TEXT, cloud_id TEXT,
    sync_attempts INTEGER NOT NULL DEFAULT 0, sync_error TEXT, starred INTEGER NOT NULL DEFAULT 0)`)
  h.db.exec(KEPT_RECORDING_SCHEMA)
  setRewindAccount(null)
  registerRewindAccountHandlers(() => h.main as never)
  window.omi = {
    wipeUserData: call('db:wipeUserData'),
    rewindSetAccount: call('rewind:setAccount')
  } as never
  await session('A')
})
afterEach(() => {
  h.db.close()
  localStorage.clear()
  vi.restoreAllMocks()
})

it('keeps unsent recordings for their owner and shows them to nobody else', async () => {
  const unsent = [null, 'failed', 'local_only', 'pending', 'posting', 'unconfirmed']
  unsent.forEach((state, i) => record(`${i}`, state))
  record('sent', 'done')
  record('chat', 'local_only', 'chat')
  const before = rows().filter((r) => r.id !== 'sent' && r.id !== 'chat')

  await session(null)
  await session('B')
  expect(rows()).toEqual([])
  // When it was moved, for a later time limit.
  expect(rows('kept_recording').every((r) => Date.now() - Number(r.kept_at) < 60_000)).toBe(true)
  record('of-b', 'pending')
  await session(null)
  await session('C')
  expect(rows()).toEqual([])

  await session(null)
  await session('A')
  expect(rows()).toEqual(before)
  await session(null)
  await session('B')
  expect(ids()).toEqual(['of-b'])
})

it('brings a recording back once: deleted afterwards, it stays deleted', async () => {
  record('mine', 'pending')
  await session('B')
  await session('A')
  expect(ids()).toEqual(['mine'])
  expect(rows('kept_recording')).toEqual([])
  h.db.exec('DELETE FROM local_conversation')
  await session('B')
  await session('A')
  expect(ids()).toEqual([])
})

it('reaches the server once, under its owner, after another account came and went', async () => {
  record('mine', 'posting') // the app closed before the answer: the server may have it
  await session(null)
  await session('B')
  expect(ids()).toEqual([]) // nothing to show, count, play or send
  await teardownUserData('B', 'sign-out')
  await session(null)
  await session('A')

  // Like the server: one conversation per session key.
  const server = new Map<string, string>()
  const post = vi.fn(async (req: { client_session_id: string }) => {
    server.set(req.client_session_id, 'cloud')
    return { id: 'cloud' }
  })
  const upload = async (): Promise<void> => {
    for (const row of rows().filter((r) => r.sync_state !== 'done')) {
      await syncConversation(
        {
          id: row.id as string,
          startedAt: 1,
          endedAt: 2,
          segments: JSON.parse(row.segments_json as string),
          syncState: 'unconfirmed' // what reading an interrupted upload makes of it
        },
        {
          post,
          listRecent: async () => [],
          countFailedCheck: async () => {},
          claim: async () => true,
          persist: async (id, patch) => updateConversationSyncOn(h.db as never, id, patch)
        }
      )
    }
  }
  await upload()
  await session('B')
  await session('A')
  await upload()
  expect(post).toHaveBeenCalledTimes(1)
  expect([...server.keys()]).toEqual(['mine'])
})

it('keeps no copy when the person signs out', async () => {
  record('mine', 'pending')
  await teardownUserData('A', 'sign-out')
  expect(rows()).toEqual([])
  expect(rows('kept_recording')).toEqual([])
})

it('clears nothing, and lets nobody else in, when recordings cannot be kept', async () => {
  record('mine', 'pending')
  h.db.exec('DROP TABLE kept_recording')
  await expect(session('B')).rejects.toThrow()
  expect(ids()).toEqual(['mine'])
})

it('loses nothing when a recording cannot be brought back yet', async () => {
  record('mine', 'pending')
  record('other', 'pending')
  await session('B')
  h.db.exec(`CREATE TRIGGER full BEFORE INSERT ON local_conversation WHEN NEW.id = 'other'
             BEGIN SELECT RAISE(ABORT, 'disk full'); END`)
  await session('A')
  expect(ids()).toEqual([])
  expect(rows('kept_recording')).toHaveLength(2)
  h.db.exec('DROP TRIGGER full')
  await session(null)
  await session('A')
  expect(ids()).toEqual(['mine', 'other'])
})
