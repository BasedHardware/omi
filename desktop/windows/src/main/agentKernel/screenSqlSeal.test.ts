// `execute_sql` with "Screen Sharing in Chat" off, on a real SQLite file that holds
// made-up screen data. Nothing that came off the screen may come back, however the
// query is written.
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { TASK_TABLES_SCHEMA } from '../ipc/taskStore'
import { selectWithoutScreenData, type SealedDb } from '../ipc/screenSqlSeal'
import { createExecuteSqlExecutor } from './productToolExecutors'

const SECRET = /bank|4711/i
const ctx = { sessionId: 's1', adapterId: 'pi-mono', signal: new AbortController().signal }
let dir: string
let path: string
let sharing = false

beforeAll(() => {
  dir = mkdtempSync(join(tmpdir(), 'omi-seal-'))
  path = join(dir, 'omi.db')
  const db = new DatabaseSync(path)
  db.exec(TASK_TABLES_SCHEMA)
  db.exec(`
    CREATE TABLE rewind_frames (id INTEGER PRIMARY KEY, ts INTEGER, app TEXT, window_title TEXT, ocr_text TEXT);
    CREATE VIRTUAL TABLE rewind_frames_fts USING fts5(ocr_text, window_title, app, content='rewind_frames', content_rowid='id');
    CREATE TABLE insights (id INTEGER PRIMARY KEY, headline TEXT);
    CREATE TABLE focus_sessions (id INTEGER PRIMARY KEY, description TEXT, window_title TEXT);
    CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE memories (id INTEGER PRIMARY KEY, content TEXT, category TEXT, source_app TEXT, window_title TEXT, context_summary TEXT, screenshot_id INTEGER, created_at INTEGER);
    CREATE TABLE app_usage (exe_path TEXT PRIMARY KEY, exe_name TEXT, total_seconds INTEGER);
    INSERT INTO rewind_frames VALUES (1, 10, 'Chrome', 'My bank', 'Bank balance 4711');
    INSERT INTO rewind_frames_fts(rewind_frames_fts) VALUES ('rebuild');
    INSERT INTO insights VALUES (1, 'Bank fee found');
    INSERT INTO focus_sessions VALUES (1, 'Reading the bank page', 'My bank');
    INSERT INTO memories VALUES (1, 'Likes tea', 'system', 'Chrome', 'My bank', 'On the bank page', 1, 5);
    INSERT INTO app_usage VALUES ('c:/chrome.exe', 'Chrome', 60);
    INSERT INTO action_items (description, window_title, context_summary, current_activity, metadata_json, source_app, screenshot_id, created_at, updated_at)
      VALUES ('Send the deck', 'My bank', 'On the bank page', 'Bank login', '{"t":"bank"}', 'Chrome', 1, 5, 5);`)
  db.close()
})
afterAll(() => rmSync(dir, { recursive: true, force: true }))

const plain = (sql: string): { columns: string[]; rows: unknown[][] } => {
  const db = new DatabaseSync(path, { readOnly: true })
  try {
    const rows = db.prepare(sql).all()
    return { columns: Object.keys(rows[0] ?? {}), rows: rows.map((r) => Object.values(r)) }
  } finally {
    db.close()
  }
}
const run = (query: string): Promise<string> =>
  createExecuteSqlExecutor({
    runQuery: plain,
    runWithoutScreen: (sql) =>
      selectWithoutScreenData(new DatabaseSync(':memory:') as unknown as SealedDb, path, sql),
    isSharingEnabled: () => sharing
  })({ query }, ctx) as Promise<string>

describe('execute_sql with screen sharing off, on real SQLite', () => {
  it.each([
    ['plain', 'SELECT ocr_text FROM rewind_frames'],
    ['parentheses around the table', 'SELECT * FROM (rewind_frames)'],
    ['parentheses in a join', 'SELECT * FROM memories m JOIN (rewind_frames) f ON f.id = m.id'],
    ['IN table', 'SELECT content FROM memories WHERE id IN rewind_frames_fts'],
    [
      'a CTE that borrows the name',
      'SELECT id, ocr_text FROM rewind_frames UNION SELECT * FROM (WITH rewind_frames AS (SELECT 1, 2) SELECT * FROM rewind_frames)'
    ],
    [
      'renamed columns',
      'WITH t(a,b,c,d,e,f,g,h) AS (SELECT * FROM memories) SELECT a,b,c,d,e,f FROM t'
    ],
    [
      'renamed by a union',
      'SELECT 1 a, 2 b, 3 c, 4 d, 5 e, 6 f, 7 g, 8 h UNION ALL SELECT * FROM memories'
    ],
    ['join', 'SELECT m.content, f.ocr_text FROM memories m JOIN rewind_frames f ON f.id = m.id'],
    ['subquery', 'SELECT (SELECT ocr_text FROM rewind_frames LIMIT 1) AS x FROM memories'],
    [
      'full-text search',
      "SELECT ocr_text FROM rewind_frames_fts WHERE rewind_frames_fts MATCH 'bank'"
    ],
    ['double quotes', 'SELECT "ocr_text" FROM "rewind_frames"'],
    ['brackets', 'SELECT [window_title] FROM [memories]'],
    ['backticks and schema', 'SELECT `window_title` FROM main.`action_items`'],
    ['screen column of a task', 'SELECT window_title AS t FROM action_items'],
    [
      'screen column in a filter',
      "SELECT 'bank' AS hit FROM memories WHERE window_title LIKE '%bank%'"
    ],
    ['a comment inside', 'SELECT ocr_text FROM/**/rewind_frames'],
    ['insights', 'SELECT headline FROM (insights)'],
    ['focus', 'SELECT description FROM focus_sessions'],
    ['PRAGMA', 'PRAGMA table_info(rewind_frames)'],
    ['pragma function', "SELECT name FROM (pragma_table_info('rewind_frames'))"],
    ['sqlite_master', "SELECT sql, 'bank' FROM (sqlite_master) WHERE name = 'rewind_frames'"],
    ['FTS shadow table', 'SELECT * FROM (rewind_frames_fts_content)'],
    ['everything of a task', 'SELECT * FROM action_items'],
    ['everything of a memory', 'SELECT * FROM memories']
  ])('returns no screen data: %s', async (_name, query) => {
    const out = await run(query)
    expect(out.replace(query, '')).not.toMatch(SECRET)
    expect(out).not.toContain('ocr_text')
  })

  it.each([
    ['SELECT content FROM memories', 'Likes tea'],
    ['SELECT * FROM memories', 'Likes tea'],
    ['SELECT description FROM action_items WHERE completed = 0', 'Send the deck'],
    ['SELECT exe_name, SUM(total_seconds) s FROM app_usage GROUP BY exe_name', 'Chrome | 60'],
    ['SELECT m.content, a.description FROM memories m JOIN action_items a ON a.id = m.id', 'deck'],
    ['SELECT "content" FROM "main"."memories"', 'Likes tea']
  ])('still answers: %s', async (query, expected) => {
    expect(await run(query)).toContain(expected)
  })

  it('says that sharing is off when a screen table or column was asked for', async () => {
    for (const q of [
      'SELECT ocr_text FROM rewind_frames',
      'SELECT * FROM (rewind_frames)',
      'SELECT window_title FROM memories',
      'SELECT "m"."window_title" FROM memories m'
    ])
      expect(await run(q)).toMatch(/^POLICY_DENIED: .*disabled_by_user_setting/)
  })

  it('reads the screen tables when sharing is on', async () => {
    sharing = true
    try {
      expect(await run('SELECT ocr_text FROM rewind_frames')).toContain('4711')
    } finally {
      sharing = false
    }
  })
})
