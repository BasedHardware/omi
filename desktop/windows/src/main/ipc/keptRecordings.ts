// Recordings that exist only on this computer, kept when another account signs in.
//
// An expired session does not erase anything, but the next account's sign-in clears the
// database. Recordings the server does not have are moved here first, in the same
// transaction. Nothing reads this table except the owner's own next sign-in. Driver-agnostic
// like dbWipe.ts, so the SQL is unit-testable under node:sqlite.

export const KEPT_RECORDING_SCHEMA = `
  CREATE TABLE IF NOT EXISTS kept_recording (
    owner TEXT NOT NULL,
    id TEXT NOT NULL,
    data TEXT NOT NULL,
    kept_at INTEGER NOT NULL,
    PRIMARY KEY (owner, id)
  );
`

type SqlValue = string | number | null

export interface KeptRecordingsDb {
  exec(sql: string): void
  prepare(sql: string): {
    run: (...params: SqlValue[]) => unknown
    all: (...params: SqlValue[]) => unknown[]
  }
}

/** Copy what `owner` has not uploaded yet. Runs inside the wipe's transaction. */
export function keepUnsentRecordingsOn(d: KeptRecordingsDb, owner: string): void {
  const rows = d
    .prepare("SELECT * FROM local_conversation WHERE kind <> 'chat' AND sync_state IS NOT 'done'")
    .all() as { id: string }[]
  const keep = d.prepare(
    'INSERT OR REPLACE INTO kept_recording (owner, id, data, kept_at) VALUES (?, ?, ?, ?)'
  )
  for (const row of rows) keep.run(owner, row.id, JSON.stringify(row), Date.now())
}

/** Give `owner` their recordings back. All or none. */
export function restoreKeptRecordingsOn(d: KeptRecordingsDb, owner: string): void {
  d.exec('BEGIN')
  try {
    const kept = d.prepare('SELECT data FROM kept_recording WHERE owner = ?').all(owner) as {
      data: string
    }[]
    for (const { data } of kept) {
      const row = JSON.parse(data) as Record<string, SqlValue>
      const columns = Object.keys(row)
      d.prepare(
        `INSERT OR IGNORE INTO local_conversation (${columns.join(', ')})
         VALUES (${columns.map(() => '?').join(', ')})`
      ).run(...Object.values(row))
    }
    d.prepare('DELETE FROM kept_recording WHERE owner = ?').run(owner)
    d.exec('COMMIT')
  } catch (e) {
    d.exec('ROLLBACK')
    throw e
  }
}
