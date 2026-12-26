// Proves the `local_conversation` created_at index (from the SAME importable DDL
// db.ts ships) flips listLocalConversations()'s read from a full scan + temp-b-tree
// sort to an index-ordered scan. Run against a REAL SQLite via node:sqlite —
// db.ts's better-sqlite3 is rebuilt for Electron's ABI and can't load under
// plain-node vitest (same constraint as dbSchema.track4.test.ts).
import { DatabaseSync } from 'node:sqlite'
import { describe, expect, it } from 'vitest'
import { LOCAL_CONVERSATION_SCHEMA, PRUNE_SYNCED_RECORDING } from './localConversationSchema'

// Minimal local_conversation baseline (the columns the read query needs). The
// TABLE is not what this test guards against drift — the INDEX is, and that comes
// from the imported LOCAL_CONVERSATION_SCHEMA below, not a re-declared copy.
const BASE = `
  CREATE TABLE local_conversation (
    id TEXT PRIMARY KEY,
    started_at INTEGER NOT NULL,
    ended_at INTEGER NOT NULL,
    transcript TEXT NOT NULL,
    created_at INTEGER NOT NULL
  );
`

// The stable shape of listLocalConversations()'s read (db.ts). The SELECT column
// list does not affect the planner's ORDER BY decision, so the bare form is the
// faithful probe.
const READ_QUERY = 'SELECT * FROM local_conversation ORDER BY created_at DESC'

function makeDb(withIndex: boolean): DatabaseSync {
  const db = new DatabaseSync(':memory:')
  db.exec(BASE)
  if (withIndex) db.exec(LOCAL_CONVERSATION_SCHEMA)
  // A few rows so the planner has something to order.
  const insert = db.prepare(
    'INSERT INTO local_conversation (id, started_at, ended_at, transcript, created_at) VALUES (?, 0, 0, ?, ?)'
  )
  for (let i = 0; i < 50; i++) insert.run(`c${i}`, 't', i)
  return db
}

function queryPlan(db: DatabaseSync): string {
  return (db.prepare(`EXPLAIN QUERY PLAN ${READ_QUERY}`).all() as { detail: string }[])
    .map((r) => r.detail)
    .join(' | ')
}

describe('local_conversation created_at index', () => {
  it('without the index, the read scans + sorts with a temp b-tree', () => {
    const plan = queryPlan(makeDb(false))
    expect(plan).toMatch(/TEMP B-TREE/i) // the sort we are removing
    expect(plan).not.toContain('idx_local_conversation_created_at')
  })

  it('with the index, the read is an index-ordered scan (no temp-b-tree sort)', () => {
    const plan = queryPlan(makeDb(true))
    expect(plan).toContain('idx_local_conversation_created_at')
    expect(plan).not.toMatch(/TEMP B-TREE/i)
  })
})

describe('atomic cleanup of completed uploads', () => {
  it.each([
    "sync_state = 'pending'",
    "sync_state = 'posting'",
    "sync_state = 'failed'",
    "kind = 'chat'",
    "title = 'renamed'",
    'cloud_id = NULL',
    "cloud_id = 'other'",
    'ended_at = 3',
    'started_at = 0',
    "transcript = 'changed since the sweep began'"
  ])('leaves the row intact if it changed before deletion: %s', (change) => {
    const db = makeDb(true)
    try {
      db.exec(`
        ALTER TABLE local_conversation ADD COLUMN title TEXT;
        ALTER TABLE local_conversation ADD COLUMN kind TEXT DEFAULT 'recording';
        ALTER TABLE local_conversation ADD COLUMN sync_state TEXT DEFAULT 'done';
        ALTER TABLE local_conversation ADD COLUMN cloud_id TEXT DEFAULT 'cloud';
        UPDATE local_conversation SET started_at = 1, ended_at = 2;
        UPDATE local_conversation SET ${change} WHERE id = 'c0';
      `)
      const prune = db.prepare(PRUNE_SYNCED_RECORDING)
      expect(prune.run('c0', 'cloud', 2, 't').changes).toBe(0)
      expect(prune.run('c1', 'cloud', 2, 't').changes).toBe(1)
    } finally {
      db.close()
    }
  })
})
