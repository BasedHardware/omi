// Moves the Rewind rows of an account that is no longer signed in to its own database
// file, and back when that account returns. Driver-agnostic like dbWipe.ts, so it is
// unit-testable with node:sqlite.

import { isCorruptionError } from './dbRecovery'

export interface HoldDb {
  exec(sql: string): unknown
  prepare(sql: string): { run(...params: unknown[]): unknown; all(...params: unknown[]): unknown[] }
}

/** Derived text and vectors go with the frames. The FTS index follows by trigger. */
const TABLES = ['rewind_frames', 'rewind_embeddings', 'rewind_embedding_vectors'] as const
type Table = (typeof TABLES)[number]
type Schema = 'main' | 'held'

function columns(d: HoldDb, schema: Schema, table: Table): string[] {
  const rows = d.prepare(`PRAGMA ${schema}.table_info(${table})`).all() as { name: string }[]
  return rows.map((r) => r.name)
}

/** Columns both sides have: an update may have changed the schema in between. */
function sharedColumns(d: HoldDb, table: Table): string[] {
  const held = new Set(columns(d, 'held', table))
  return columns(d, 'main', table).filter((c) => held.has(c))
}

function inTransaction<T>(d: HoldDb, fn: () => T): T {
  d.exec('BEGIN')
  try {
    const out = fn()
    d.exec('COMMIT')
    return out
  } catch (e) {
    d.exec('ROLLBACK')
    throw e
  }
}

function withHeld<T>(d: HoldDb, file: string, fn: () => T): T {
  d.prepare('ATTACH DATABASE ? AS held').run(file)
  try {
    return inTransaction(d, fn)
  } finally {
    d.exec('DETACH DATABASE held')
  }
}

/** Copy the frames `f` that match `where`, with their text and vectors. A frame is the
 *  same one when its time and file match; ids are assigned anew. Repeating it is safe. */
function copy(d: HoldDb, from: Schema, to: Schema, where: string, params: unknown[]): void {
  const cols = sharedColumns(d, 'rewind_frames').filter((c) => c !== 'id')
  d.prepare(
    `INSERT INTO ${to}.rewind_frames (${cols.join(', ')})
     SELECT ${cols.map((c) => `f.${c}`).join(', ')} FROM ${from}.rewind_frames f
      WHERE ${where} AND NOT EXISTS (
        SELECT 1 FROM ${to}.rewind_frames t WHERE t.ts = f.ts AND t.image_path = f.image_path
      )
      ORDER BY f.id`
  ).run(...params)
  d.prepare(
    `INSERT OR IGNORE INTO ${to}.rewind_embeddings (frame_id, hash)
     SELECT t.id, e.hash FROM ${from}.rewind_frames f
       JOIN ${from}.rewind_embeddings e ON e.frame_id = f.id
       JOIN ${to}.rewind_frames t ON t.ts = f.ts AND t.image_path = f.image_path
      WHERE ${where}`
  ).run(...params)
  const vec = sharedColumns(d, 'rewind_embedding_vectors').join(', ')
  d.prepare(
    `INSERT OR IGNORE INTO ${to}.rewind_embedding_vectors (${vec})
     SELECT ${vec} FROM ${from}.rewind_embedding_vectors
      WHERE hash IN (
        SELECT e.hash FROM ${from}.rewind_frames f
          JOIN ${from}.rewind_embeddings e ON e.frame_id = f.id
         WHERE ${where}
      )`
  ).run(...params)
}

/** Files live either in one account's dir (`<accountsPrefix>…`) or in the older shared
 *  layout. A row that points into another account's dir is not this owner's. */
const OWNED = '(substr(f.image_path, 1, length(?)) <> ? OR substr(f.image_path, 1, length(?)) = ?)'
const ownedParams = (ownerDir: string, accountsPrefix: string): string[] => [
  accountsPrefix,
  accountsPrefix,
  ownerDir,
  ownerDir
]

/** Copy the owner's Rewind rows into `file`. The caller clears the main tables afterwards. */
export function holdRewindRowsOn(
  d: HoldDb,
  file: string,
  ownerDir: string,
  accountsPrefix: string
): void {
  withHeld(d, file, () => {
    for (const table of TABLES) {
      const [{ sql }] = d
        .prepare(`SELECT sql FROM main.sqlite_master WHERE type = 'table' AND name = '${table}'`)
        .all() as { sql: string }[]
      if (columns(d, 'held', table).length === 0) {
        d.exec(sql.replace(/^CREATE TABLE\s+["'`[]?\w+["'`\]]?/i, `CREATE TABLE held.${table}`))
      }
    }
    d.exec('CREATE INDEX IF NOT EXISTS held.idx_held_frames_ts ON rewind_frames(ts)')
    copy(d, 'main', 'held', OWNED, ownedParams(ownerDir, accountsPrefix))
  })
}

/** Copy the next `limit` rows after `afterId` back. Returns the last id it handled, or
 *  null when none were left: only then may the caller delete the file. */
export function restoreRewindRowsOn(
  d: HoldDb,
  file: string,
  afterId: number,
  limit: number,
  ownerDir: string,
  accountsPrefix: string
): number | null {
  return withHeld(d, file, () => {
    if (columns(d, 'held', 'rewind_frames').length === 0) return null
    const ids = d
      .prepare('SELECT id FROM held.rewind_frames WHERE id > ? ORDER BY id LIMIT ?')
      .all(afterId, limit) as { id: number }[]
    if (ids.length === 0) return null
    const last = ids[ids.length - 1].id
    copy(d, 'held', 'main', `f.id > ? AND f.id <= ? AND ${OWNED}`, [
      afterId,
      last,
      ...ownedParams(ownerDir, accountsPrefix)
    ])
    return last
  })
}

/** `check` runs SQLite's quick_check. True only when SQLite reports damage: anything else,
 *  such as a file that is in use, is thrown. */
export function isDamageReported(check: () => unknown): boolean {
  try {
    return check() !== 'ok'
  } catch (e) {
    if (isCorruptionError(e)) return true
    throw e
  }
}

/** The files named by the rows in a held file. None when a quit left it without tables. */
export function heldImagePathsOn(held: HoldDb): string[] {
  if (columns(held, 'main', 'rewind_frames').length === 0) return []
  const rows = held.prepare('SELECT image_path FROM rewind_frames').all() as {
    image_path: string
  }[]
  return rows.map((r) => r.image_path)
}

/** Delete rows older than `cutoffTs`, with their derived text and vectors. `held` is a
 *  connection to the held file itself. */
export function pruneHeldRewindRowsOn(held: HoldDb, cutoffTs: number): void {
  inTransaction(held, () => {
    held.prepare('DELETE FROM rewind_frames WHERE ts < ?').run(cutoffTs)
    held.exec(`
      DELETE FROM rewind_embeddings WHERE frame_id NOT IN (SELECT id FROM rewind_frames);
      DELETE FROM rewind_embedding_vectors
       WHERE hash NOT IN (SELECT hash FROM rewind_embeddings WHERE hash IS NOT NULL)`)
  })
}

/** Remove every Rewind row from the main tables. */
export function deleteRewindRowsOn(d: HoldDb): void {
  inTransaction(d, () => {
    for (const table of TABLES) d.exec(`DELETE FROM ${table}`)
  })
}
