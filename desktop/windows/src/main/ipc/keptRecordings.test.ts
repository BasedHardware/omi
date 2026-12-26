// The app can be killed at any moment of an account switch. A real process dies at every
// step of the move and of the way back; the recording must be in exactly one place.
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

/** Run one direction in its own process, which kills itself before SQL statement `step`. */
function dieAt(file: string, step: number, kept: boolean): Promise<{ killed: boolean }> {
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
    ${kept ? "restoreKeptRecordingsOn(db, 'A')" : "wipeUserDataOn(db, () => keepUnsentRecordingsOn(db, 'A'))"}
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

it.each([
  ['the move', false, 'local_conversation', 'kept_recording'],
  ['the way back', true, 'kept_recording', 'local_conversation']
])('killed at any step of %s, the recording is kept once', async (_, kept, from, to) => {
  // BEGIN, read, copy, first deletes; the last deletes, COMMIT and what follows it.
  const all = kept ? 6 : USER_DATA_TABLES.length + 5
  const steps = kept ? [0, 1, 2, 3, 4, 5] : [0, 1, 2, 3, 4, all - 4, all - 3, all - 2, all - 1]
  const seen = await Promise.all(
    steps.map(async (step) => {
      const file = join(dir, `${step}.db`)
      seed(file, kept)
      const { killed } = await dieAt(file, step, kept)
      const db = open(file)
      const where = places(db)
      // The next start does the same again, and the recording still exists once.
      if (kept) bringBack(db)
      else move(db)
      const after = places(db)
      db.close()
      return { killed, where, after }
    })
  )
  expect(seen.filter((s) => s.killed).length).toBeGreaterThanOrEqual(5)
  for (const { killed, where, after } of seen) {
    expect(where).toEqual([killed ? from : to])
    expect(after).toEqual([to])
  }
}, 60_000)
