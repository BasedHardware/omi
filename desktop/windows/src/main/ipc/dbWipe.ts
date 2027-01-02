// Sign-out user-data wipe, kept driver-agnostic (no better-sqlite3 import) so it
// is unit-testable under plain-node vitest with node:sqlite — db.ts's native
// better-sqlite3 dep is built for Electron's ABI and can't load there. Same
// pattern as dbMigrations.ts.
//
// Every table in the local database holds user-scoped data (conversations +
// sync outbox, live captions, the local knowledge graph, onboarding brain-map,
// app-usage stats, rewind frames, proactive insights, indexed files). On a
// user-initiated sign-out we DELETE all rows so a different account signing in
// on the same machine starts clean (privacy). The legacy keyframe cleanup
// tables are intentionally excluded: they are install-scoped retry authority
// and are retired only after their physical image files unlink successfully (or
// return ENOENT). Rows only, not schema (DELETE, not DROP), are changed here.

export const USER_DATA_TABLES = [
  'caption_event',
  'local_conversation',
  'indexed_files',
  'local_kg_nodes',
  'local_kg_edges',
  'onboarding_kg_nodes',
  'onboarding_kg_edges',
  'app_usage',
  'rewind_frames',
  'insights',
  // --- Track 4: user-scoped tables added for Rewind/Conversations/capture ---
  // rewind_frames_fts is deliberately absent: its rows are derived from
  // rewind_frames via AFTER-DELETE triggers, so `DELETE FROM rewind_frames`
  // above already empties the FTS index. app_meta is also absent — it holds
  // app-level flags (clean-exit, launch-at-login migrated) that must survive
  // sign-out.
  'conversation_folders',
  'conversation_speaker_names',
  // PR8: LiveNotes — both the notes and their session anchor are user content.
  'transcription_sessions',
  'live_notes',
  'rescue_segments',
  'rewind_embeddings',
  // The vectors themselves — derived from the user's screen content, so they must
  // go on an account switch just like the frame->content mapping above.
  'rewind_embedding_vectors',
  'file_index_meta',
  // Track 2's voice-turn outbox holds queued user voice-message data; it must be
  // cleared on account switch (drift-guard caught it missing — see dbWipe.test.ts).
  'voice_turn_outbox',
  // --- Track 3 (proactive) ---
  // Pre-cloud AI-profile history. No longer created (the backend owns the
  // profile), but an upgraded install keeps it until the AI profile service has
  // uploaded its newest text (see legacyProfileTable.ts). Clearing it on sign-out
  // is what keeps that upload to the account that wrote it.
  'ai_user_profiles',
  'focus_sessions',
  // Screen-extracted memories — user data derived from the user's screen; must be
  // cleared on account switch just like focus_sessions / the rewind frames above.
  'memories',
  // Local task storage (Track 3). Both are user content; their FTS shadow tables
  // (action_items_fts / staged_tasks_fts) are derived via triggers and emptied by
  // these DELETEs, so they are deliberately absent (like rewind_frames_fts). DDL
  // lives in taskStore.ts, which dbWipe.test.ts's drift guard also scans.
  'action_items',
  'task_pending_edits',
  'staged_tasks',
  'jit_trigger_mirror',
  'jit_fact_mirror',
  'jit_history_mirror',
  'jit_playbook_mirror',
  'jit_alias_mirror',
  'jit_snapshot_receipt',
  'jit_ledger_snapshot_receipt',
  'jit_wakeup_receipt',
  'jit_ambient_context_state',
  'jit_feedback_outbox',
  'jit_proactivity_reservation_receipt',
  'jit_temporary_frame'
] as const

// Minimal DB surface the wipe needs — satisfied by both better-sqlite3 (prod)
// and node:sqlite DatabaseSync (test).
export interface WipeableDb {
  exec(sql: string): void
  // The wipe runs each DELETE with no bound params, so a no-arg `run` keeps the
  // interface assignable from both better-sqlite3 and node:sqlite Statements
  // (whose own `run` accept optional/variadic params).
  prepare(sql: string): { run: () => unknown; get: () => unknown }
}

// Tables that may legitimately be absent: the JIT mirrors (fail-open additive
// bootstrap) and the legacy AI-profile table (absent on fresh installs, dropped
// after its one-time upload).
const OPTIONAL_TABLES = new Set<string>(
  USER_DATA_TABLES.filter((t) => t.startsWith('jit_') || t === 'ai_user_profiles')
)

function tableExists(d: WipeableDb, table: (typeof USER_DATA_TABLES)[number]): boolean {
  // USER_DATA_TABLES is a compile-time allowlist, so interpolating its table
  // name is safe and keeps this compatible with both SQLite drivers.
  return Boolean(
    d.prepare(`SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '${table}'`).get()
  )
}

let wipedAt = -Infinity

/** Whether this recording started before the last wipe: it then belongs to the account that
 *  left, and saving it now would show it to the next one. A chat has no recording to end. */
export function startedBeforeWipe(c: { startedAt: number; kind?: string }): boolean {
  return c.kind !== 'chat' && c.startedAt < wipedAt
}

/** Clear every user-data table in one transaction. Rolls back on any failure so a
 *  partial wipe can't leave one account's data behind while dropping another's. `keep` runs
 *  first, in the same transaction: when it fails, nothing is cleared. */
export function wipeUserDataOn(d: WipeableDb, keep?: () => void): void {
  d.exec('BEGIN')
  try {
    keep?.()
    for (const table of USER_DATA_TABLES) {
      // Legacy data bootstrap is additive and deliberately fail-open for the
      // app. If it failed before creating every optional mirror table, account
      // switching must still erase all legacy user data atomically.
      if (OPTIONAL_TABLES.has(table) && !tableExists(d, table)) continue
      d.prepare(`DELETE FROM ${table}`).run()
    }
    d.exec('COMMIT')
  } catch (e) {
    d.exec('ROLLBACK')
    throw e
  }
  wipedAt = Date.now()
}
