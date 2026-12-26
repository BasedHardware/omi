// The app can be killed at any moment of an account switch. A real process dies at the
// critical steps of the move and of the way back; the recording must be in exactly one place.
import { execFile } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { USER_DATA_TABLES, wipeUserDataOn } from './dbWipe'
import {
  KEPT_RECORDING_SCHEMA,
  keepUnsentRecordingsOn,
  restoreKeptRecordingsOn
} from './keptRecordings'

let dir: string
const open = (file: string): DatabaseSync => {
  const db = new DatabaseSync(file)
  db.exec('PRAGMA journal_mode = WAL')
  return db
}
const move = (db: DatabaseSync): void =>
  wipeUserDataOn(db, () => keepUnsentRecordingsOn(db as never, 'A'))
const bringBack = (db: DatabaseSync): void => restoreKeptRecordingsOn(db as never, 'A')
const places = (db: DatabaseSync): string[] =>
  ['local_conversation', 'kept_recording'].filter(
    (table) => db.prepare(`SELECT id FROM ${table} WHERE id = 'mine'`).all().length === 1
  )

function seed(file: string, kept: boolean): void {
  const db = open(file)
  for (const t of USER_DATA_TABLES) {
    if (t !== 'local_conversation') db.exec(`CREATE TABLE ${t} (id TEXT)`)
  }
  db.exec('CREATE TABLE local_conversation (id TEXT PRIMARY KEY, kind TEXT, sync_state TEXT)')
  db.exec(KEPT_RECORDING_SCHEMA)
  db.exec("INSERT INTO local_conversation VALUES ('mine', 'recording', 'pending')")
  if (kept) move(db)
  db.close()
}

const MOVE = "wipeUserDataOn(db, () => keepUnsentRecordingsOn(db, 'A'))"
const BRING_BACK = "restoreKeptRecordingsOn(db, 'A')"

/** Run `work` in its own process, which kills itself before SQL statement `step`. */
function dieAt(file: string, step: number, work: string): Promise<{ killed: boolean }> {
  const url = (name: string): string => JSON.stringify(new URL(name, import.meta.url).href)
  const script = `
    import { DatabaseSync } from 'node:sqlite'
    import { wipeUserDataOn } from ${url('./dbWipe.ts')}
    import { keepUnsentRecordingsOn, restoreKeptRecordingsOn } from ${url('./keptRecordings.ts')}
    const real = new DatabaseSync(${JSON.stringify(file)})
    let n = 0
    const next = () => { if (n++ === ${step}) process.kill(process.pid, 'SIGKILL') }
    const db = {
      exec: (sql) => { next(); real.exec(sql) },
      prepare: (sql) => {
        const s = real.prepare(sql)
        return {
          run: (...p) => { next(); return s.run(...p) },
          all: (...p) => { next(); return s.all(...p) },
          get: (...p) => s.get(...p)
        }
      }
    }
    ${work}
    process.stdout.write('finished')`
  return new Promise((resolve, reject) =>
    execFile(
      process.execPath,
      ['--experimental-strip-types', '--input-type=module', '-e', script],
      (error, stdout, stderr) => {
        if (stdout === 'finished') return resolve({ killed: false })
        // A script that failed for another reason proves nothing.
        if (/Error/.test(stderr)) return reject(new Error(stderr))
        resolve({ killed: Boolean(error) })
      }
    )
  )
}

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), 'omi-kept-'))
})
afterEach(() => rmSync(dir, { recursive: true, force: true }))

// Statement numbers. The move: BEGIN, read, copy, one delete per table, COMMIT. The way
// back: BEGIN, read, insert, delete, COMMIT. The last number of each is past the end.
const deleted = USER_DATA_TABLES.indexOf('local_conversation') + 4
const commit = USER_DATA_TABLES.length + 3
it.each([
  ['the move', false, [2, 3, deleted, commit], commit + 1],
  ['the way back', true, [2, 3, 4], 5]
] as const)('killed during %s, the recording is kept once', async (_, kept, steps, end) => {
  const [from, to] = kept
    ? ['kept_recording', 'local_conversation']
    : ['local_conversation', 'kept_recording']
  await Promise.all(
    [...steps, end].map(async (step) => {
      const file = join(dir, `${step}.db`)
      seed(file, kept)
      const { killed } = await dieAt(file, step, kept ? BRING_BACK : MOVE)
      expect(killed).toBe(step !== end)
      const db = open(file)
      expect(places(db)).toEqual([killed ? from : to])
      // The next start does the same again, and the recording still exists once.
      if (kept) bringBack(db)
      else move(db)
      expect(places(db)).toEqual([to])
      db.close()
    })
  )
}, 120_000)

// A meeting's text when the session expires: written in one statement.
it.each([
  ['before', 0, 0],
  ['after', 1, 1]
])('killed right %s a meeting is saved, there is no half row', async (_, step, saved) => {
  const file = join(dir, 'meeting.db')
  seed(file, false)
  const insert = "INSERT INTO local_conversation VALUES ('meeting', 'recording', 'local_only')"
  const work = `db.prepare(${JSON.stringify(insert)}).run(); next()`
  expect((await dieAt(file, step, work)).killed).toBe(true)
  const db = open(file)
  move(db)
  expect(db.prepare('SELECT id FROM local_conversation').all()).toEqual([])
  bringBack(db)
  const rows = db.prepare("SELECT id FROM local_conversation WHERE id = 'meeting'").all()
  expect(rows).toHaveLength(saved)
  db.close()
}, 120_000)
