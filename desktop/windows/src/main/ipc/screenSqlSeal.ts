// `execute_sql` while "Screen Sharing in Chat" is off.
//
// The query never meets omi.db. It runs in a fresh in-memory database that holds a
// copy of the columns listed below and nothing else, so no way of writing the query
// can reach the screen: the frames, insights and focus tables, and the screen columns
// of tasks and memories, are not there. A table or column added to omi.db later stays
// out until somebody lists it here.
//
// Driver-agnostic like taskStore.ts, so the test runs it on node:sqlite.

const READABLE_COLUMNS: Readonly<Record<string, string>> = {
  app_usage: 'exe_path exe_name category total_seconds last_used distinct_days first_seen',
  action_items:
    'id backend_id backend_synced description completed deleted deleted_by source conversation_id ' +
    'priority category tags_json due_at confidence relevance_score scored_at from_staged sort_order ' +
    'indent_level created_at updated_at',
  staged_tasks:
    'id backend_id backend_synced description completed deleted deleted_by source conversation_id ' +
    'priority category tags_json due_at confidence relevance_score scored_at created_at updated_at',
  local_conversation:
    'id started_at ended_at transcript created_at kind messages title sync_state segments_json ' +
    'cloud_id sync_attempts sync_error starred folder_id',
  conversation_folders: 'id name color icon order_idx is_system conversation_count updated_at',
  conversation_speaker_names: 'conversation_id speaker_id name person_id is_user',
  memories: 'id content category confidence backend_id backend_synced created_at',
  ai_user_profiles: 'id profile_text generated_at backend_synced',
  onboarding_kg_nodes: 'node_id label node_type aliases_json created_at updated_at',
  onboarding_kg_edges: 'edge_id source_id target_id label created_at',
  local_kg_nodes: 'id label node_type summary source created_at aliases_json source_refs',
  local_kg_edges: 'id source_id target_id label created_at'
}

/** What a query can ask for that the copy leaves out, to tell "sharing is off" from a
 *  typo. Only the wording of the answer depends on this list. */
const SCREEN_NAMES: ReadonlySet<string> = new Set(
  (
    'rewind_frames rewind_frames_fts insights focus_sessions ' +
    'source_app window_title context_summary current_activity metadata_json screenshot_id'
  ).split(' ')
)

export interface SealedDb {
  exec(sql: string): unknown
  prepare(sql: string): {
    reader?: boolean
    run(...params: string[]): unknown
    all(...params: string[]): unknown[]
    columns(): { name: string }[]
  }
  close(): unknown
}

/**
 * Run a read-only SELECT over the listed columns of the database file `sourcePath`.
 * `db` must be a new, empty in-memory database; it is closed here. The source is
 * attached only while the copy is made and is gone before the query is prepared.
 */
export function selectWithoutScreenData(
  db: SealedDb,
  sourcePath: string,
  sql: string
): { columns: string[]; rows: unknown[][] } {
  try {
    db.prepare('ATTACH DATABASE ? AS source').run(sourcePath)
    const query = sql.toLowerCase()
    for (const [table, listed] of Object.entries(READABLE_COLUMNS)) {
      if (!query.includes(table)) continue // not asked for, so not worth copying
      const present = new Set(
        (db.prepare(`PRAGMA source.table_info(${table})`).all() as { name: string }[]).map(
          (column) => column.name
        )
      )
      const columns = listed.split(' ').filter((column) => present.has(column))
      if (columns.length === 0) continue
      db.exec(`CREATE TABLE main.${table} AS SELECT ${columns.join(', ')} FROM source.${table}`)
    }
    db.exec('DETACH DATABASE source')

    const stmt = db.prepare(sql)
    if (stmt.reader === false) throw new Error('statement is not a read query')
    const columns = stmt.columns().map((column) => column.name)
    const rows = (stmt.all() as Record<string, unknown>[]).map((row) => columns.map((c) => row[c]))
    return { columns, rows }
  } finally {
    db.close()
  }
}

/** True when a query failed because it asked for something from the screen. */
export function isMissingScreenData(error: unknown): boolean {
  const message = error instanceof Error ? error.message : ''
  const name = /no such (?:table|column): .*?(\w+)"?(?: - |$)/i.exec(message)?.[1]
  return name !== undefined && SCREEN_NAMES.has(name.toLowerCase())
}
