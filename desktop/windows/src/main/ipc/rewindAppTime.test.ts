import { DatabaseSync } from 'node:sqlite'
import { describe, expect, it } from 'vitest'
import { rewindAppTimeOn } from './rewindAppTime'
import type { TaskStoreDb } from './taskStore'

function dbWith(frames: [ts: number, app: string, title?: string][]): TaskStoreDb {
  const db = new DatabaseSync(':memory:')
  db.exec('CREATE TABLE rewind_frames (ts INTEGER, app TEXT, window_title TEXT)')
  const insert = db.prepare('INSERT INTO rewind_frames VALUES (?, ?, ?)')
  for (const [ts, app, title] of frames) insert.run(ts, app, title ?? '')
  return db as unknown as TaskStoreDb
}

describe('rewindAppTimeOn', () => {
  it('counts the time an unchanged screen stayed open, not its few saved frames', () => {
    // Ten minutes of reading: one frame every 30 s, then a switch to another app.
    const frames: [number, string][] = Array.from({ length: 20 }, (_, i) => [i * 30_000, 'Reader'])
    const rows = rewindAppTimeOn(dbWith([...frames, [600_000, 'Code']]), 0, 700_000)
    expect(rows.map((r) => [r.app, r.activeMs, r.count])).toEqual([
      ['Reader', 600_000, 20],
      ['Code', 1_000, 1]
    ])
  })

  it('does not count a pause in capture', () => {
    const rows = rewindAppTimeOn(dbWith([[0, 'Code'], [3_600_000, 'Code']]), 0, 4_000_000)
    expect(rows[0].activeMs).toBe(2_000)
  })

  it('adds up every window title of an app, however many there are', () => {
    const frames = Array.from({ length: 100 }, (_, i): [number, string, string] => [
      i * 1_000,
      'Chrome',
      `tab ${i}`
    ])
    expect(rewindAppTimeOn(dbWith(frames), 0, 100_000)).toMatchObject([
      { app: 'Chrome', count: 100, activeMs: 100_000 }
    ])
  })
})
