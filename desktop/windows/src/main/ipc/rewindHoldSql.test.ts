// Against real SQLite through node:sqlite, with the same tables and triggers as db.ts.
import { mkdtempSync, rmSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { REWIND_EMBEDDING_DDL } from './rewindEmbeddingSchema'
import {
  deleteRewindRowsOn,
  heldImagePathsOn,
  holdRewindRowsOn,
  isDamageReported,
  pruneHeldRewindRowsOn,
  restoreRewindRowsOn
} from './rewindHoldSql'

const DDL = `
  CREATE TABLE IF NOT EXISTS rewind_frames (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL,
    ocr_text TEXT NOT NULL DEFAULT '', image_path TEXT NOT NULL
  );
  CREATE VIRTUAL TABLE rewind_frames_fts USING fts5(
    ocr_text, content='rewind_frames', content_rowid='id'
  );
  CREATE TRIGGER rewind_frames_ai AFTER INSERT ON rewind_frames BEGIN
    INSERT INTO rewind_frames_fts(rowid, ocr_text) VALUES (new.id, new.ocr_text);
  END;
  CREATE TRIGGER rewind_frames_ad AFTER DELETE ON rewind_frames BEGIN
    INSERT INTO rewind_frames_fts(rewind_frames_fts, rowid, ocr_text)
    VALUES ('delete', old.id, old.ocr_text);
  END;`

let dir: string
let file: string
let db: DatabaseSync

const OWNER = ['/rewind/account-a/', '/rewind/account-'] as const
const hold = (target = file): void => holdRewindRowsOn(db, target, ...OWNER)
function restore(limit = 200): void {
  let last: number | null = 0
  while (last !== null) last = restoreRewindRowsOn(db, file, last, limit, ...OWNER)
}

function add(ts: number, text: string, path = `/rewind/${ts}.jpg`): number {
  const { lastInsertRowid } = db
    .prepare('INSERT INTO rewind_frames (ts, ocr_text, image_path) VALUES (?, ?, ?)')
    .run(ts, text, path)
  db.prepare('INSERT INTO rewind_embeddings VALUES (?, ?)').run(lastInsertRowid, `hash-${ts}`)
  db.prepare('INSERT INTO rewind_embedding_vectors VALUES (?, 1, ?, ?, 0)').run(
    `hash-${ts}`,
    'model',
    new Uint8Array([ts % 256])
  )
  return Number(lastInsertRowid)
}
function wipe(): void {
  for (const t of ['rewind_frames', 'rewind_embeddings', 'rewind_embedding_vectors']) {
    db.exec(`DELETE FROM ${t}`)
  }
}
const all = (sql: string): unknown[] =>
  db
    .prepare(sql)
    .all()
    .map((r) => ({ ...r }))
const frames = (): unknown[] =>
  all('SELECT id, ts, ocr_text, image_path FROM rewind_frames ORDER BY ts')
const search = (word: string): unknown[] =>
  all(`SELECT rowid FROM rewind_frames_fts WHERE rewind_frames_fts MATCH '${word}'`)

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), 'omi-rewind-hold-'))
  file = join(dir, "held 'a'.db")
  db = new DatabaseSync(join(dir, 'omi.db'))
  db.exec('PRAGMA journal_mode = WAL')
  db.exec(DDL)
  db.exec(REWIND_EMBEDDING_DDL)
})
afterEach(() => {
  db.close()
  rmSync(dir, { recursive: true, force: true })
})

describe('holding Rewind rows', () => {
  it('brings frames, search and vectors back', () => {
    const content = (): unknown[] => [
      all(`SELECT f.ts, f.ocr_text, f.image_path, e.hash FROM rewind_frames f
             JOIN rewind_embeddings e ON e.frame_id = f.id ORDER BY f.ts`),
      all('SELECT * FROM rewind_embedding_vectors ORDER BY hash')
    ]
    add(1000, 'alpha')
    add(2000, 'beta')
    const before = content()

    hold()
    wipe()
    add(3000, 'gamma') // the next account
    wipe()
    expect(search('alpha')).toEqual([])

    restore()
    expect(content()).toEqual(before)
    expect(search('alpha')).toHaveLength(1)
  })

  it('can be repeated after an interruption without duplicates', () => {
    add(1000, 'alpha')
    hold()
    hold()
    restore()
    restore()
    expect(frames()).toHaveLength(1)
  })

  it('keeps text and vector with their frame when its id is taken', () => {
    const id = add(1000, 'alpha')
    hold()
    wipe()
    db.exec("DELETE FROM sqlite_sequence WHERE name = 'rewind_frames'")
    expect(add(5000, 'other')).toBe(id)

    restore()
    expect(frames()).toEqual([
      { id: id + 1, ts: 1000, ocr_text: 'alpha', image_path: '/rewind/1000.jpg' },
      { id, ts: 5000, ocr_text: 'other', image_path: '/rewind/5000.jpg' }
    ])
    expect(all('SELECT * FROM rewind_embeddings ORDER BY frame_id')).toEqual([
      { frame_id: id, hash: 'hash-5000' },
      { frame_id: id + 1, hash: 'hash-1000' }
    ])
  })

  it('comes back complete when a restore stops halfway and the account changes again', () => {
    for (let ts = 1; ts <= 5; ts++) add(ts, `text${ts}`)
    hold()
    wipe()
    expect(restoreRewindRowsOn(db, file, 0, 2, ...OWNER)).not.toBeNull()
    add(6, 'text6')
    hold()
    wipe()
    restore(2)
    expect((frames() as { ts: number }[]).map((f) => f.ts)).toEqual([1, 2, 3, 4, 5, 6])
    expect(all('SELECT * FROM rewind_embeddings')).toHaveLength(6)
  })

  it("leaves out rows that point into another account's folder", () => {
    add(1000, 'mine', '/rewind/account-a/1000.jpg')
    add(2000, 'older layout')
    add(3000, 'other', '/rewind/account-b/3000.jpg')
    hold()
    wipe()
    restore()
    expect((frames() as { ts: number }[]).map((f) => f.ts)).toEqual([1000, 2000])
    expect(all('SELECT hash FROM rewind_embedding_vectors')).toHaveLength(2)
  })

  it("does not bring back a row that names another account's file", () => {
    add(1000, 'mine')
    hold()
    wipe()
    const held = new DatabaseSync(file)
    held.exec(`INSERT INTO rewind_frames (ts, ocr_text, image_path)
               VALUES (2000, 'other', '/rewind/account-b/2000.jpg')`)
    expect(heldImagePathsOn(held)).toEqual(['/rewind/1000.jpg', '/rewind/account-b/2000.jpg'])
    held.close()
    restore()
    expect((frames() as { ts: number }[]).map((f) => f.ts)).toEqual([1000])
  })

  it('finds no files in a held file that a quit left empty', () => {
    expect(heldImagePathsOn(new DatabaseSync(':memory:'))).toEqual([])
  })

  it('takes only a report of damage for damage', () => {
    const fail = (code: string) => (): never => {
      throw Object.assign(new Error(code), { code })
    }
    expect(isDamageReported(() => 'ok')).toBe(false)
    expect(isDamageReported(() => 'row 3 missing from index')).toBe(true)
    expect(isDamageReported(fail('SQLITE_CORRUPT'))).toBe(true)
    expect(isDamageReported(fail('SQLITE_NOTADB'))).toBe(true)
    for (const code of ['SQLITE_BUSY', 'SQLITE_CANTOPEN', 'EPERM']) {
      expect(() => isDamageReported(fail(code))).toThrow(code)
    }
  })

  it('deletes every Rewind row with its search text and vectors', () => {
    add(1000, 'alpha')
    deleteRewindRowsOn(db)
    expect(frames()).toEqual([])
    expect(search('alpha')).toEqual([])
    expect(all('SELECT * FROM rewind_embedding_vectors')).toEqual([])
  })

  it('restores rows held before a column was added', () => {
    add(1000, 'alpha')
    hold()
    wipe()
    db.exec("ALTER TABLE rewind_frames ADD COLUMN extra TEXT NOT NULL DEFAULT 'x'")
    restore()
    expect(all('SELECT ts, extra FROM rewind_frames')).toEqual([{ ts: 1000, extra: 'x' }])
  })

  it('prunes old held rows with their text and vectors', () => {
    add(1000, 'alpha')
    add(2000, 'beta')
    hold()
    wipe()
    const held = new DatabaseSync(file)
    pruneHeldRewindRowsOn(held, 1500)
    held.close()
    restore()
    expect(frames()).toHaveLength(1)
    expect(all('SELECT hash FROM rewind_embedding_vectors')).toEqual([{ hash: 'hash-2000' }])
  })

  it('leaves the main rows alone and detaches when the file cannot be used', () => {
    add(1000, 'alpha')
    expect(() => hold(join(dir, 'missing', 'held.db'))).toThrow()
    expect(frames()).toHaveLength(1)
    hold()
  })
})
