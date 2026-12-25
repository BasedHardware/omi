// Work that exists only on this computer when its owner's local data is wiped: recordings that
// never uploaded and tasks the server never got. It is parked, encrypted, in a file of its own
// and handed back only when the same account signs in again, so the next account starts clean and
// the first one loses nothing. Kept out of the database on purpose: chat tools can query that.
// Driver-agnostic SQL (no better-sqlite3 import), like dbWipe.ts.

import { createHash } from 'crypto'
import { app, safeStorage } from 'electron'
import { existsSync, readFileSync, rmSync } from 'fs'
import { join } from 'path'
import { atomicWriteFileSync } from '../mcp/atomicWrite'

type Row = Record<string, string | number | null>
type Parked = Partial<Record<ParkedTable, Row[]>>

export interface ParkingDb {
  exec(sql: string): void
  prepare(sql: string): {
    run: (...params: unknown[]) => unknown
    all: (...params: unknown[]) => unknown[]
  }
}

// `drop`: columns that mean nothing after the wipe (row ids, pointers into wiped tables) or can
// be computed again.
const TABLES = {
  // The recordings signOut.ts asks about before it deletes them (isOnlyOnThisComputer).
  local_conversation: {
    where:
      "kind = 'recording' AND COALESCE(sync_state, '') <> 'done' AND " +
      "(TRIM(transcript) <> '' OR COALESCE(segments_json, '[]') <> '[]')",
    drop: ['folder_id'],
    same: 'id = @id'
  },
  // What getUnsyncedActionItemsOn re-sends.
  action_items: {
    where: "backend_synced = 0 AND COALESCE(backend_id, '') = '' AND deleted = 0",
    drop: ['id', 'embedding', 'screenshot_id'],
    same: 'description = @description AND created_at = @created_at'
  }
} as const
type ParkedTable = keyof typeof TABLES
const TABLE_NAMES = Object.keys(TABLES) as ParkedTable[]

/** Parked rows of one account. The file name does not say whose it is. */
export function parkedFile(ownerUid: string, dir = app.getPath('userData')): string {
  const name = createHash('sha256').update(ownerUid).digest('hex').slice(0, 32)
  return join(dir, `parked-${name}.bin`)
}

function readParked(file: string): Parked {
  if (!existsSync(file)) return {}
  const encrypted = Buffer.from(readFileSync(file, 'utf8'), 'base64')
  return JSON.parse(safeStorage.decryptString(encrypted)) as Parked
}

/** Call right before the wipe. Without OS encryption nothing is parked. `recordings` is false
 *  when the owner has just agreed to delete them. */
export function parkUnsentWork(
  d: ParkingDb,
  file: string,
  { recordings }: { recordings: boolean }
): void {
  const found: Parked = {}
  for (const table of TABLE_NAMES) {
    if (table === 'local_conversation' && !recordings) continue
    const { where, drop } = TABLES[table]
    const rows = d.prepare(`SELECT * FROM ${table} WHERE ${where}`).all() as Row[]
    if (rows.length === 0) continue
    found[table] = rows.map((row) =>
      Object.fromEntries(
        Object.entries(row).filter(([c]) => !(drop as readonly string[]).includes(c))
      )
    )
  }
  if (Object.keys(found).length === 0) return
  if (!safeStorage.isEncryptionAvailable()) throw new Error('no OS encryption to park with')
  // Rows a failed restore left behind stay parked, unless the file cannot be read any more.
  let before: Parked = {}
  try {
    before = readParked(file)
  } catch (e) {
    console.warn('[parked] earlier file is unreadable:', (e as Error).message)
  }
  for (const table of TABLE_NAMES) {
    if (before[table]) found[table] = [...before[table], ...(found[table] ?? [])]
  }
  const encrypted = safeStorage.encryptString(JSON.stringify(found)).toString('base64')
  atomicWriteFileSync(file, encrypted, 0o600)
}

/** Put an account's parked rows back after it signs in. Returns how many. */
export function restoreUnsentWork(d: ParkingDb, file: string): number {
  if (!existsSync(file)) return 0
  const parked = readParked(file)
  let restored = 0
  d.exec('BEGIN')
  try {
    for (const table of TABLE_NAMES) {
      const rows = parked[table] ?? []
      if (rows.length === 0) continue
      // An update may have dropped a column since.
      const known = new Set(
        (d.prepare(`PRAGMA table_info(${table})`).all() as { name: string }[]).map((c) => c.name)
      )
      for (const row of rows) {
        const columns = Object.keys(row).filter((c) => known.has(c))
        const sameValues: unknown[] = []
        const same = TABLES[table].same.replace(/@(\w+)/g, (_, c: string) => {
          sameValues.push(row[c])
          return '?'
        })
        d.prepare(
          `INSERT INTO ${table} (${columns.join(', ')})
             SELECT ${columns.map(() => '?').join(', ')}
              WHERE NOT EXISTS (SELECT 1 FROM ${table} WHERE ${same})`
        ).run(...columns.map((c) => row[c]), ...sameValues)
        restored++
      }
    }
    d.exec('COMMIT')
  } catch (e) {
    d.exec('ROLLBACK')
    throw e
  }
  rmSync(file, { force: true })
  return restored
}
