import { DatabaseSync } from 'node:sqlite'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createExecuteSqlExecutor } from '../agentKernel/productToolExecutors'
import {
  executeSql,
  executeReadOnlySql,
  isReadOnlySql,
  tablesAllowed
} from '../assistants/insight/sql'
import { guardSelect } from '../../shared/sqlGuard'
import { registerKgHandlers } from './kg'

const { handle, execSafeSelect, excluded } = vi.hoisted(() => ({
  handle: vi.fn(),
  execSafeSelect: vi.fn(),
  excluded: [] as string[]
}))
vi.mock('electron', () => ({ app: { on: vi.fn() }, ipcMain: { handle, on: vi.fn() } }))
vi.mock('./db', () => ({ execSafeSelect }))
vi.mock('../rewind/rewindSettings', () => ({ rewindQueryExclusions: () => excluded }))
vi.mock('../insight/state', () => ({ getInsightSettings: () => ({ denylist: ['Editor'] }) }))

const main = { mainFrame: {}, isDestroyed: () => false }
registerKgHandlers(() => main as never)
const invoke = handle.mock.calls.find(([channel]) => channel === 'kg:executeSql')![1]
const event = { sender: main, senderFrame: main.mainFrame }
let db: DatabaseSync
const runQuery = vi.fn((sql: string) => {
  const rows = db.prepare(sql).all()
  return { columns: Object.keys(rows[0] ?? {}), rows: rows.map((row) => Object.values(row)) }
})
const exec = createExecuteSqlExecutor({ runQuery })
const ask = (query: string) => exec({ query }, {} as never)

beforeEach(() => {
  vi.clearAllMocks()
  excluded.length = 0
  db = new DatabaseSync(':memory:')
  db.exec(`
    CREATE TABLE local_conversation(id TEXT);
    INSERT INTO local_conversation VALUES ('sample');
    CREATE TABLE local_kg_nodes(id TEXT);
    CREATE TABLE local_kg_edges(id TEXT);
    CREATE TABLE indexed_files(folder TEXT, modified_at INTEGER, file_type TEXT);
    INSERT INTO indexed_files VALUES ('plans', 1, 'text');
    CREATE TABLE caption_event(id TEXT);
    CREATE TABLE rewind_frames(app TEXT, window_title TEXT, process_name TEXT, ocr_text TEXT);
    INSERT INTO rewind_frames VALUES ('Editor','','','alpha'),('Notes','','','bravo'),('Bitwarden','','','charlie');
    CREATE VIRTUAL TABLE rewind_frames_fts USING fts5(ocr_text);
    INSERT INTO rewind_frames_fts SELECT ocr_text FROM rewind_frames;
    ATTACH ':memory:' AS aux;
    CREATE TABLE aux.local_conversation(id TEXT);
  `)
  execSafeSelect.mockImplementation((sql: string) => db.prepare(sql).all())
})
afterEach(() => db.close())

it('accepts requests from the active view', async () => {
  for (const other of [
    { ...event, sender: {} },
    { ...event, senderFrame: {} },
    { ...event, senderFrame: null }
  ]) {
    await expect(invoke(other, 'SELECT 1')).rejects.toThrow()
  }
  expect(execSafeSelect).not.toHaveBeenCalled()
})

it('returns the expected local results', async () => {
  const sql =
    "SELECT folder, MAX(modified_at) AS last_modified FROM indexed_files WHERE file_type != 'application' GROUP BY folder ORDER BY last_modified DESC LIMIT 1"
  expect(await invoke(event, sql)).toEqual([{ folder: 'plans', last_modified: 1 }])
  for (const table of ['local_kg_nodes', 'local_kg_edges', 'local_conversation']) {
    await invoke(event, 'SELECT id FROM ' + table)
  }
  expect(execSafeSelect).toHaveBeenLastCalledWith(
    expect.stringMatching(/^SELECT \* FROM \(.*\) LIMIT 200$/)
  )
  expect(await ask(sql)).toMatch(/^Error:/)
})

function nested(table: string): string[] {
  const inner = `WITH ${table} AS (SELECT 1) SELECT 1 FROM ${table}`
  return [
    `SELECT * FROM ${table} WHERE EXISTS (${inner})`,
    `SELECT * FROM (${inner}) UNION ALL SELECT * FROM ${table}`,
    `SELECT (${inner}) FROM ${table}`,
    `SELECT (${inner}), (SELECT count(*) FROM ${table})`
  ]
}

const pragmas = ['pragma_database_list', "pragma_table_info('app_meta')"].flatMap((name) => [
  'SELECT * FROM ' + name,
  'WITH p AS (SELECT * FROM ' + name + ') SELECT * FROM p'
])
it('handles named operations consistently', () => {
  for (const sql of pragmas) {
    expect(isReadOnlySql(sql)).toBe(false)
    expect(() => guardSelect(sql)).toThrow()
  }
})

it('validates inputs before execution', async () => {
  for (const sql of [
    ...nested('caption_event'),
    ...pragmas,
    'SELECT * FROM main.local_conversation',
    'SELECT * FROM (SELECT * FROM "AuX" /* db */ . [local_conversation])',
    'SELECT * FROM caption_event',
    'WITH caption_event AS (SELECT 1) SELECT * FROM main.caption_event',
    'WITH "Caption_Event" AS (SELECT 1) SELECT * FROM [MaIn].`CAPTION_EVENT`',
    'SELECT * FROM caption_event WINDOW caption_event AS (ORDER BY id)',
    'SELECT * FROM (caption_event)',
    'SELECT 1 IN caption_event',
    'SELECT 1 IN aux.local_conversation',
    'SELECT 1; SELECT * FROM local_conversation',
    'SELECT * FROM (SELECT 1) x, caption_event',
    'SELECT * FROM local_conversation a JOIN local_conversation b ON a.id=b.id, caption_event',
    'WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM r) SELECT MAX(x) FROM r',
    'WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM r LIMIT -1) SELECT MAX(x) FROM r',
    'WITH r(x) AS MATERIALIZED (SELECT 1 UNION ALL SELECT x+1 FROM r) SELECT MAX(x) FROM r'
  ]) {
    expect(executeSql(sql, runQuery), sql).toMatch(/^Error:/)
    expect(executeReadOnlySql(sql, runQuery, new Set(['local_conversation'])), sql).toMatch(
      /^Error:/
    )
    expect(await ask(sql), sql).toMatch(/^Error:/)
    await expect(invoke(event, sql), sql).rejects.toThrow()
  }
  for (const table of [
    'app_meta',
    'rewind_frames',
    'rewind_frames_fts',
    'live_notes',
    'sqlite_master'
  ]) {
    await expect(invoke(event, 'SELECT * FROM ' + table)).rejects.toThrow()
  }
  expect(runQuery).not.toHaveBeenCalled()
  expect(execSafeSelect).not.toHaveBeenCalled()
})

it('handles optional values in order', () => {
  for (const sql of [
    'WITH a() AS (SELECT 1) SELECT 1',
    'WITH a(x,) AS (SELECT 1) SELECT 1',
    'WITH a AS NOT (SELECT 1) SELECT 1',
    'SELECT 1 WITH a AS (SELECT 1)',
    'WITH x AS () SELECT * FROM x'
  ]) {
    expect(tablesAllowed(sql), sql).toBe(false)
  }
})

it('supports combined operations', async () => {
  for (const sql of [
    'WITH recent AS (SELECT id FROM [LOCAL_conversation]) SELECT id FROM recent',
    'WITH a(x) AS MATERIALIZED (SELECT id FROM local_conversation), b AS NOT MATERIALIZED (SELECT x FROM a) SELECT x FROM b',
    'WITH a AS (SELECT id FROM local_conversation) SELECT * FROM (WITH b AS (SELECT * FROM a) SELECT * FROM b)'
  ]) {
    expect(await ask(sql), sql).toContain('sample')
    expect(await invoke(event, sql)).toHaveLength(1)
  }
})

it('refreshes the selection between requests', async () => {
  for (const sql of [
    ...nested('rewind_frames_fts'),
    'WITH "Rewind_Frames" AS (SELECT 1) SELECT * FROM rewind_frames',
    'SELECT * FROM (WITH rewind_frames AS (SELECT 1) SELECT * FROM rewind_frames)',
    'SELECT * FROM main.rewind_frames'
  ]) {
    expect(executeSql(sql, runQuery, ['Editor'])).toMatch(/^Error:/)
    expect(await ask(sql)).toMatch(/^Error:/)
  }
  expect(runQuery).not.toHaveBeenCalled()
  const query = 'WITH r AS (SELECT ocr_text FROM rewind_frames) SELECT * FROM r'
  const first = await ask(query)
  expect(first).toContain('bravo')
  expect(first).not.toContain('alpha')
  expect(first).not.toContain('charlie')
  excluded.push('nOtEs')
  db.exec("INSERT INTO rewind_frames VALUES ('Notes','','','delta')")
  expect(await ask(query)).toBe('No results')
  expect(executeSql(query, runQuery, ['Editor', 'Notes', 'Bitwarden'])).toBe('No results')
})
