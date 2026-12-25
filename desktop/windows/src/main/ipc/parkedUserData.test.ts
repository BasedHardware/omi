// What one account had not uploaded yet must survive the wipe that lets the next account start
// clean, and must come back only for its owner. Real SQLite via node:sqlite, like dbWipe.test.ts.
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ available: true }))
vi.mock('electron', () => ({
  app: { getPath: (): string => '/unused' },
  safeStorage: {
    isEncryptionAvailable: (): boolean => h.available,
    encryptString: (s: string): Buffer => Buffer.from(s, 'utf8').map((b) => b ^ 0x5a) as Buffer,
    decryptString: (b: Buffer): string => Buffer.from(b.map((x) => x ^ 0x5a)).toString('utf8')
  }
}))

import * as parked from './parkedUserData'
import { TASK_TABLES_SCHEMA } from './taskStore'

const { parkedFile } = parked
// node:sqlite types its parameters more narrowly than the driver-agnostic interface.
const parkUnsentWork = (d: DatabaseSync, ...rest: [string, { recordings: boolean }]): void =>
  parked.parkUnsentWork(d as unknown as parked.ParkingDb, ...rest)
const restoreUnsentWork = (d: DatabaseSync, file: string): number =>
  parked.restoreUnsentWork(d as unknown as parked.ParkingDb, file)

let dir: string
let db: DatabaseSync

beforeEach(() => {
  h.available = true
  dir = mkdtempSync(join(tmpdir(), 'parked-'))
  db = new DatabaseSync(':memory:')
  db.exec(`CREATE TABLE local_conversation (
    id TEXT PRIMARY KEY, started_at INTEGER NOT NULL, ended_at INTEGER NOT NULL,
    transcript TEXT NOT NULL, created_at INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'recording',
    messages TEXT, title TEXT, sync_state TEXT NOT NULL DEFAULT 'local_only', segments_json TEXT,
    cloud_id TEXT, sync_attempts INTEGER NOT NULL DEFAULT 0, sync_error TEXT, folder_id TEXT)`)
  db.exec(TASK_TABLES_SCHEMA)
})
afterEach(() => {
  db.close()
  rmSync(dir, { recursive: true, force: true })
})

function recording(id: string, syncState: string, transcript = 'hello', kind = 'recording'): void {
  db.prepare(
    `INSERT INTO local_conversation (id, started_at, ended_at, transcript, created_at, kind, sync_state, title)
     VALUES (?, 1, 2, ?, 3, ?, ?, 'My title')`
  ).run(id, transcript, kind, syncState)
}
function task(description: string, synced: number, deleted = 0): void {
  db.prepare(
    `INSERT INTO action_items (description, backend_synced, backend_id, deleted, created_at, updated_at, due_at)
     VALUES (?, ?, ?, ?, 10, 11, 99)`
  ).run(description, synced, synced ? `srv-${description}` : null, deleted)
}
function wipe(): void {
  db.exec('DELETE FROM local_conversation; DELETE FROM action_items')
}
const recordings = (): string[] =>
  (db.prepare('SELECT id FROM local_conversation ORDER BY id').all() as { id: string }[]).map(
    (r) => r.id
  )
const tasks = (): string[] =>
  (
    db.prepare('SELECT description FROM action_items ORDER BY description').all() as {
      description: string
    }[]
  ).map((r) => r.description)

describe('parked unsent work', () => {
  it('A signs out, B signs in, A returns: A has everything back and B saw none of it', () => {
    recording('failed-upload', 'failed')
    recording('meeting', 'local_only')
    recording('uploaded', 'done')
    recording('empty', 'local_only', '  ')
    recording('chat', 'local_only', 'hi', 'chat')
    task('buy milk', 0)
    task('on the server', 1)
    task('deleted', 0, 1)

    parkUnsentWork(db, parkedFile('userA', dir), { recordings: true })
    wipe()
    expect(restoreUnsentWork(db, parkedFile('userB', dir))).toBe(0)
    expect(recordings()).toEqual([])
    expect(tasks()).toEqual([])

    expect(restoreUnsentWork(db, parkedFile('userA', dir))).toBe(3)
    expect(recordings()).toEqual(['failed-upload', 'meeting'])
    expect(tasks()).toEqual(['buy milk'])
    expect(
      db
        .prepare(
          "SELECT transcript, title, sync_state FROM local_conversation WHERE id = 'failed-upload'"
        )
        .get()
    ).toEqual({ transcript: 'hello', title: 'My title', sync_state: 'failed' })
    expect(db.prepare('SELECT due_at, backend_synced FROM action_items').get()).toEqual({
      due_at: 99,
      backend_synced: 0
    })
    expect(existsSync(parkedFile('userA', dir))).toBe(false)
  })

  it('leaves out recordings the owner agreed to delete, and keeps their tasks', () => {
    recording('meeting', 'local_only')
    task('buy milk', 0)
    parkUnsentWork(db, parkedFile('userA', dir), { recordings: false })
    wipe()
    restoreUnsentWork(db, parkedFile('userA', dir))
    expect(recordings()).toEqual([])
    expect(tasks()).toEqual(['buy milk'])
  })

  it('adds to what is already parked, and never makes a second copy', () => {
    const file = parkedFile('userA', dir)
    recording('first', 'failed')
    task('buy milk', 0)
    parkUnsentWork(db, file, { recordings: true })
    recording('second', 'failed')
    parkUnsentWork(db, file, { recordings: true })
    restoreUnsentWork(db, file)
    expect(recordings()).toEqual(['first', 'second'])
    expect(tasks()).toEqual(['buy milk'])
  })

  it('drops a column that an update removed', () => {
    const file = parkedFile('userA', dir)
    recording('first', 'failed')
    parkUnsentWork(db, file, { recordings: true })
    wipe()
    db.exec('ALTER TABLE local_conversation DROP COLUMN sync_error')
    expect(restoreUnsentWork(db, file)).toBe(1)
  })

  it('keeps the file when putting the rows back fails', () => {
    const file = parkedFile('userA', dir)
    recording('first', 'failed')
    parkUnsentWork(db, file, { recordings: true })
    db.exec('ALTER TABLE local_conversation RENAME TO gone')
    expect(() => restoreUnsentWork(db, file)).toThrow()
    db.exec('ALTER TABLE gone RENAME TO local_conversation')
    wipe()
    expect(restoreUnsentWork(db, file)).toBe(1)
  })

  it('writes no readable text, and nothing at all without encryption', () => {
    const file = parkedFile('userA', dir)
    recording('first', 'failed', 'secret words')
    parkUnsentWork(db, file, { recordings: true })
    const raw = readFileSync(file, 'utf8')
    expect(raw).not.toContain('secret words')
    expect(Buffer.from(raw, 'base64').toString('utf8')).not.toContain('secret words')
    expect(file).not.toContain('userA')

    rmSync(file)
    h.available = false
    expect(() => parkUnsentWork(db, file, { recordings: true })).toThrow()
    expect(existsSync(file)).toBe(false)
  })

  it('a damaged file does not stop later work from being kept', () => {
    const file = parkedFile('userA', dir)
    writeFileSync(file, 'garbage')
    recording('first', 'failed')
    parkUnsentWork(db, file, { recordings: true })
    wipe()
    expect(restoreUnsentWork(db, file)).toBe(1)
  })
})
