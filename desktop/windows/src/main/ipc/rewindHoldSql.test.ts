// Against real SQLite through node:sqlite, with the same tables and triggers as db.ts.
import { mkdtempSync, rmSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { REWIND_EMBEDDING_DDL } from './rewindEmbeddingSchema'
import { holdRewindRowsOn, pruneHeldRewindRowsOn, restoreRewindRowsOn } from './rewindHoldSql'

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

function add(ts: number, text: string): number {
  const { lastInsertRowid } = db
    .prepare('INSERT INTO rewind_frames (ts, ocr_text, image_path) VALUES (?, ?, ?)')
    .run(ts, text, `/rewind/${ts}.jpg`)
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
  it('brings frames, search and vectors back exactly as they were', () => {
    add(1000, 'alpha')
    add(2000, 'beta')
    const before = [
      frames(),
      all('SELECT * FROM rewind_embeddings'),
      all('SELECT * FROM rewind_embedding_vectors')
    ]

    holdRewindRowsOn(db, file)
    wipe()
    add(3000, 'gamma') // the next account
    wipe()
    expect(search('alpha')).toEqual([])

    restoreRewindRowsOn(db, file)
    expect([
      frames(),
      all('SELECT * FROM rewind_embeddings'),
      all('SELECT * FROM rewind_embedding_vectors')
    ]).toEqual(before)
    expect(search('alpha')).toHaveLength(1)
  })

  it('can be repeated after an interruption without duplicates', () => {
    add(1000, 'alpha')
    holdRewindRowsOn(db, file)
    holdRewindRowsOn(db, file)
    restoreRewindRowsOn(db, file)
    restoreRewindRowsOn(db, file)
    expect(frames()).toHaveLength(1)
  })

  it('gives a frame a new id when its id is taken, and keeps the other vector', () => {
    const id = add(1000, 'alpha')
    holdRewindRowsOn(db, file)
    wipe()
    db.exec("DELETE FROM sqlite_sequence WHERE name = 'rewind_frames'")
    expect(add(5000, 'other')).toBe(id)

    restoreRewindRowsOn(db, file)
    expect(frames()).toEqual([
      { id: id + 1, ts: 1000, ocr_text: 'alpha', image_path: '/rewind/1000.jpg' },
      { id, ts: 5000, ocr_text: 'other', image_path: '/rewind/5000.jpg' }
    ])
    expect(all('SELECT * FROM rewind_embeddings')).toEqual([{ frame_id: id, hash: 'hash-5000' }])
  })

  it('restores rows held before a column was added', () => {
    add(1000, 'alpha')
    holdRewindRowsOn(db, file)
    wipe()
    db.exec("ALTER TABLE rewind_frames ADD COLUMN extra TEXT NOT NULL DEFAULT 'x'")
    restoreRewindRowsOn(db, file)
    expect(all('SELECT ts, extra FROM rewind_frames')).toEqual([{ ts: 1000, extra: 'x' }])
  })

  it('prunes old held rows with their text and vectors', () => {
    add(1000, 'alpha')
    add(2000, 'beta')
    holdRewindRowsOn(db, file)
    wipe()
    pruneHeldRewindRowsOn(db, file, 1500)
    restoreRewindRowsOn(db, file)
    expect(frames()).toHaveLength(1)
    expect(all('SELECT hash FROM rewind_embedding_vectors')).toEqual([{ hash: 'hash-2000' }])
  })

  it('leaves the main rows alone and detaches when the file cannot be used', () => {
    add(1000, 'alpha')
    expect(() => holdRewindRowsOn(db, join(dir, 'missing', 'held.db'))).toThrow()
    expect(frames()).toHaveLength(1)
    holdRewindRowsOn(db, file)
  })
})
