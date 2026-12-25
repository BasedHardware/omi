// Moves the Rewind rows of an account that is no longer signed in to its own database
// file, and back when that account returns. Driver-agnostic like dbWipe.ts, so it is
// unit-testable with node:sqlite.

export interface HoldDb {
  exec(sql: string): unknown
  prepare(sql: string): { run(...params: unknown[]): unknown; all(): unknown[] }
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

function withHeld<T>(d: HoldDb, file: string, fn: () => T): T {
  d.prepare('ATTACH DATABASE ? AS held').run(file)
  try {
    d.exec('BEGIN')
    try {
      const out = fn()
      d.exec('COMMIT')
      return out
    } catch (e) {
      d.exec('ROLLBACK')
      throw e
    }
  } finally {
    d.exec('DETACH DATABASE held')
  }
}

/** Copy every Rewind row into `file`. The caller clears the main tables afterwards.
 *  Repeating it is safe. */
export function holdRewindRowsOn(d: HoldDb, file: string): void {
  withHeld(d, file, () => {
    for (const table of TABLES) {
      const [{ sql }] = d
        .prepare(`SELECT sql FROM main.sqlite_master WHERE type = 'table' AND name = '${table}'`)
        .all() as { sql: string }[]
      if (columns(d, 'held', table).length === 0) {
        d.exec(sql.replace(/^CREATE TABLE\s+["'`[]?\w+["'`\]]?/i, `CREATE TABLE held.${table}`))
      }
      const cols = sharedColumns(d, table).join(', ')
      d.exec(`INSERT OR IGNORE INTO held.${table} (${cols}) SELECT ${cols} FROM main.${table}`)
    }
  })
}

/** Copy the rows in `file` back. The caller deletes the file once this returns. */
export function restoreRewindRowsOn(d: HoldDb, file: string): void {
  withHeld(d, file, () => {
    const frame = sharedColumns(d, 'rewind_frames')
    const cols = frame.join(', ')
    d.exec(
      `INSERT OR IGNORE INTO main.rewind_frames (${cols}) SELECT ${cols} FROM held.rewind_frames`
    )
    // An id already in use here belongs to a different frame, so that row gets a new id.
    // Its text is embedded again later.
    const rest = frame.filter((c) => c !== 'id')
    d.exec(`
      INSERT INTO main.rewind_frames (${rest.join(', ')})
      SELECT ${rest.map((c) => `h.${c}`).join(', ')} FROM held.rewind_frames h
       WHERE NOT EXISTS (
         SELECT 1 FROM main.rewind_frames m WHERE m.ts = h.ts AND m.image_path = h.image_path
       )`)
    d.exec(`
      INSERT OR IGNORE INTO main.rewind_embeddings (frame_id, hash)
      SELECT e.frame_id, e.hash FROM held.rewind_embeddings e
        JOIN held.rewind_frames h ON h.id = e.frame_id
        JOIN main.rewind_frames m ON m.id = h.id AND m.image_path = h.image_path`)
    const vec = sharedColumns(d, 'rewind_embedding_vectors').join(', ')
    d.exec(
      `INSERT OR IGNORE INTO main.rewind_embedding_vectors (${vec}) SELECT ${vec} FROM held.rewind_embedding_vectors`
    )
  })
}

/** Delete held rows older than `cutoffTs`, with their derived text and vectors. */
export function pruneHeldRewindRowsOn(d: HoldDb, file: string, cutoffTs: number): void {
  withHeld(d, file, () => {
    d.exec(`
      DELETE FROM held.rewind_frames WHERE ts < ${Math.floor(cutoffTs)};
      DELETE FROM held.rewind_embeddings
       WHERE frame_id NOT IN (SELECT id FROM held.rewind_frames);
      DELETE FROM held.rewind_embedding_vectors
       WHERE hash NOT IN (SELECT hash FROM held.rewind_embeddings WHERE hash IS NOT NULL)`)
  })
}
