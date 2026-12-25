// The word search behind the semantic_search tool, on a real SQLite FTS5 index
// (node:sqlite: better-sqlite3 is built for Electron and cannot load here).
import { DatabaseSync } from 'node:sqlite'
import { beforeEach, describe, expect, it } from 'vitest'
import { screenWordSearch } from './screenWordSearch'

const DAY = 24 * 60 * 60_000
const NOW = 100 * DAY

let db: DatabaseSync

function add(ts: number, app: string, ocr: string): number {
  return Number(
    db
      .prepare(
        "INSERT INTO rewind_frames (ts, app, window_title, ocr_text, image_path) VALUES (?, ?, '', ?, 'x')"
      )
      .run(ts, app, ocr).lastInsertRowid
  )
}

function find(
  query: string,
  over: { since?: number; app?: string; limit?: number } = {}
): number[] {
  const search = screenWordSearch(query, { since: NOW - 7 * DAY, limit: 5, ...over })
  if (!search) return []
  return (db.prepare(search.sql).all(...search.params) as { id: number }[]).map((r) => r.id)
}

beforeEach(() => {
  db = new DatabaseSync(':memory:')
  db.exec(`
    CREATE TABLE rewind_frames (
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, app TEXT NOT NULL,
      window_title TEXT NOT NULL, process_name TEXT NOT NULL DEFAULT '', ocr_text TEXT NOT NULL,
      image_path TEXT NOT NULL, width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0,
      indexed INTEGER NOT NULL DEFAULT 0
    );
    CREATE VIRTUAL TABLE rewind_frames_fts USING fts5(
      ocr_text, window_title, app,
      content='rewind_frames', content_rowid='id', tokenize='unicode61'
    );
    CREATE TRIGGER rewind_frames_ai AFTER INSERT ON rewind_frames BEGIN
      INSERT INTO rewind_frames_fts(rowid, ocr_text, window_title, app)
      VALUES (new.id, new.ocr_text, new.window_title, new.app);
    END;
  `)
})

describe('screenWordSearch', () => {
  it('finds a recent frame behind any number of better, older matches', () => {
    for (let i = 0; i < 40; i++) add(NOW - 30 * DAY + i, 'Mail', 'invoice')
    const recent = add(NOW - DAY, 'Mail', `invoice ${'other words '.repeat(50)}`)
    expect(find('invoice')).toEqual([recent])
  })

  it('finds a frame of the wanted app behind any number of better matches in others', () => {
    for (let i = 0; i < 40; i++) add(NOW - DAY + i, 'Mail', 'invoice')
    const excel = add(NOW - DAY, 'Microsoft Excel', `invoice ${'other words '.repeat(50)}`)
    expect(find('invoice', { app: 'excel' })).toEqual([excel])
    expect(find('invoice', { app: '100%' })).toEqual([])
  })

  it('matches the app name in any case, also outside English', () => {
    const id = add(NOW - DAY, 'Телеграм', 'invoice')
    expect(find('invoice', { app: 'Теле' })).toEqual([id])
    expect(find('invoice', { app: 'теле' })).toEqual([id])
  })

  it('does not require every word, and puts the frame with the most words first', () => {
    const one = add(NOW - DAY, 'Mail', 'invoice invoice invoice')
    const two = add(NOW - 2 * DAY, 'Mail', `the invoice from Acme ${'other words '.repeat(50)}`)
    add(NOW - DAY, 'Mail', 'nothing here')
    expect(find('acme invoice paid')).toEqual([two, one])
  })

  it('does not count filler words as matches', () => {
    const filler = add(NOW - DAY, 'Mail', 'what did you read about the weather')
    const invoice = add(NOW - DAY, 'Mail', 'invoice')
    expect(find('what did I read about the invoice')[0]).toBe(invoice)
    expect(find('about the')).toEqual([filler]) // unless there is nothing else to look for
  })

  it('returns full frame rows, and nothing for a query without words', () => {
    add(NOW - DAY, 'Mail', 'invoice')
    const search = screenWordSearch('invoice', { since: 0, limit: 1 })!
    expect(db.prepare(search.sql).get(...search.params)).toMatchObject({
      app: 'Mail',
      ocrText: 'invoice',
      imagePath: 'x'
    })
    expect(screenWordSearch('?? !', { since: 0, limit: 1 })).toBeNull()
  })
})
