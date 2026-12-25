// Unit tests for the Tier-A product-tool executors (PR-3). Each executor is built
// with INJECTED fakes for its store/engine edge, so nothing here touches
// better-sqlite3, Electron, or the network. We assert: (1) the executor calls the
// backing function with the right args, (2) it formats the Mac-shaped output, and
// (3) missing/empty/invalid inputs return the right guard strings.

import { describe, it, expect, vi } from 'vitest'
import type { ActionItemRecord, RewindFrame } from '../../shared/types'
import type { TaskSearchResult } from '../assistants/tasks/toolBackends'
import type { ScreenWordSearchOptions } from '../ipc/screenWordSearch'
import {
  createSemanticSearchExecutor,
  createSearchTasksExecutor,
  createGetActionItemsExecutor,
  createCreateActionItemExecutor,
  createUpdateActionItemExecutor,
  createCompleteTaskExecutor,
  createDeleteTaskExecutor,
  parseTaskToolId
} from './productToolExecutors'
import { productManifestEntry } from './omiToolManifest'
import { defaultProductToolExecutors, WINDOWS_SERVICEABLE_PRODUCT_TOOLS } from './toolRelayBridge'

const ctx = (signal?: AbortSignal) => ({
  sessionId: 's1',
  adapterId: 'pi-mono',
  signal: signal ?? new AbortController().signal
})

function frame(over: Partial<RewindFrame>): RewindFrame {
  return {
    id: 1,
    ts: Date.now(),
    app: 'Chrome',
    windowTitle: 'Docs',
    processName: 'chrome.exe',
    ocrText: '',
    imagePath: '/x.jpg',
    width: 100,
    height: 100,
    indexed: 1,
    ...over
  }
}

function action(over: Partial<ActionItemRecord>): ActionItemRecord {
  return {
    id: 1,
    backendId: 'b1',
    backendSynced: true,
    description: 'Task one',
    completed: false,
    deleted: false,
    deletedBy: null,
    source: 'omi',
    conversationId: null,
    priority: null,
    category: null,
    tags: [],
    dueAt: null,
    screenshotId: null,
    confidence: null,
    sourceApp: null,
    windowTitle: null,
    contextSummary: null,
    currentActivity: null,
    metadataJson: null,
    relevanceScore: null,
    scoredAt: null,
    fromStaged: false,
    sortOrder: null,
    indentLevel: null,
    createdAt: 1000,
    updatedAt: 1000,
    ...over
  }
}

// --- semantic_search ---------------------------------------------------------

describe('semantic_search', () => {
  const invoice = (over: Partial<RewindFrame> = {}): RewindFrame =>
    frame({
      id: 1,
      app: 'Safari',
      windowTitle: 'Gmail',
      ocrText: 'invoice line\nnext',
      ts: Date.now(),
      ...over
    })
  const deps = (over?: Partial<Parameters<typeof createSemanticSearchExecutor>[0]>) => ({
    wordSearch: vi.fn(async () => [invoice()]),
    vectorSearch: vi.fn(async () => [] as { frame: RewindFrame; similarity: number }[]),
    ...over
  })

  it('requires a query', async () => {
    const exec = createSemanticSearchExecutor(deps())
    expect(await exec({}, ctx())).toBe('Error: query is required')
  })

  it('finds a screen by its words, with no stored vector', async () => {
    const d = deps()
    const out = await createSemanticSearchExecutor(d)({ query: 'invoice' }, ctx())
    expect(out).toContain('Found 1 screenshot(s) matching "invoice":')
    expect(out).toContain('Safari - Gmail (screenshot_id: 1, word match)')
    expect(out).toContain('Content: invoice line next') // newline collapsed to space
  })

  it('adds older frames that match by meaning, once each, and drops sub-0.3 hits', async () => {
    const d = deps({
      vectorSearch: vi.fn(async () => [
        { frame: invoice(), similarity: 0.9 }, // already a word match
        { frame: invoice({ id: 2, app: 'Excel', windowTitle: '' }), similarity: 0.82 },
        { frame: invoice({ id: 3 }), similarity: 0.2 }
      ])
    })
    const out = await createSemanticSearchExecutor(d)({ query: 'invoice' }, ctx())
    expect(out).toContain('Found 2 screenshot(s)')
    expect(out).toContain('Excel (screenshot_id: 2, similarity: 0.82)')
    expect(out).not.toContain('screenshot_id: 3')
  })

  it('filters by app_filter (case-insensitive) and days window', async () => {
    const old = invoice({ ts: Date.now() - 40 * 24 * 60 * 60 * 1000 })
    const exec = createSemanticSearchExecutor(deps({ wordSearch: vi.fn(async () => [old]) }))
    // 7-day default window excludes the 40-day-old frame → empty message.
    expect(await exec({ query: 'x' }, ctx())).toContain('No matching screen-history results')

    const recent = createSemanticSearchExecutor(deps())
    expect(await recent({ query: 'x', app_filter: 'safari' }, ctx())).toContain('Found 1')
    expect(await recent({ query: 'x', app_filter: 'word' }, ctx())).toContain('No matching')
  })

  it('hands the date and the app to the search, so they apply before its limit', async () => {
    const wordSearch = vi.fn(async (_query: string, _options: ScreenWordSearchOptions) => [
      invoice()
    ])
    const now = Date.now()
    await createSemanticSearchExecutor(deps({ wordSearch }))(
      { query: 'invoice total', days: 3, app_filter: 'Safari', limit: 5 },
      ctx()
    )
    const [query, options] = wordSearch.mock.calls[0]
    expect(query).toBe('invoice total')
    expect(options).toMatchObject({ app: 'Safari', limit: 5 })
    expect(Math.abs(options.since - (now - 3 * 24 * 60 * 60 * 1000))).toBeLessThan(5000)
  })

  it('does not promise the model a search by meaning', () => {
    const entry = JSON.stringify(productManifestEntry('semantic_search'))
    expect(entry).toMatch(/word search/i)
    expect(entry).not.toMatch(/vector|similarity|fuzzy|by meaning/i)
  })

  it('short-circuits to the empty message when the signal is already aborted', async () => {
    const controller = new AbortController()
    controller.abort()
    const d = deps()
    const exec = createSemanticSearchExecutor(d)
    expect(await exec({ query: 'x' }, ctx(controller.signal))).toContain(
      'No matching screen-history results'
    )
    expect(d.wordSearch).not.toHaveBeenCalled()
    expect(d.vectorSearch).not.toHaveBeenCalled()
  })
})

// --- search_tasks ------------------------------------------------------------

describe('search_tasks', () => {
  const results: TaskSearchResult[] = [
    {
      id: 42,
      description: 'Reply to Jane',
      status: 'active',
      similarity: 0.71,
      match_type: 'vector',
      relevance_score: null,
      source: 'action_item',
      backendId: 'be-jane'
    },
    {
      id: 9,
      description: 'Done thing',
      status: 'completed',
      similarity: 0.55,
      match_type: 'vector',
      relevance_score: null,
      source: 'action_item',
      backendId: 'be-done'
    }
  ]

  it('requires a query', async () => {
    const exec = createSearchTasksExecutor({ vectorSearch: vi.fn(async () => results) })
    expect(await exec({}, ctx())).toBe('Error: query is required')
  })

  it('drops completed by default and renders the mutation-resolvable backendId (not the rowid)', async () => {
    const vectorSearch = vi.fn(async () => results)
    const exec = createSearchTasksExecutor({ vectorSearch })
    const out = await exec({ query: 'email' }, ctx())
    expect(out).toContain('Found 1 task(s) matching "email":')
    // Regression: the id handed to the model is the backendId the mutation tools
    // resolve — NOT the raw rowid 42, which used to make every follow-up mutation fail.
    expect(out).toContain('1. [ ] Reply to Jane (similarity: 0.71, id: be-jane)')
    expect(out).not.toContain('id: 42')
    expect(out).not.toContain('Done thing')
    expect(vectorSearch).toHaveBeenCalledWith('email')
  })

  it('emits local:<rowid> for an unsynced action item (matches get_action_items)', async () => {
    const exec = createSearchTasksExecutor({
      vectorSearch: vi.fn(async () => [
        {
          id: 42,
          description: 'Just made this',
          status: 'active',
          similarity: 0.9,
          match_type: 'vector',
          relevance_score: null,
          source: 'action_item' as const,
          backendId: null
        }
      ])
    })
    const out = await exec({ query: 'x' }, ctx())
    expect(out).toContain('id: local:42')
  })

  it('flags a staged-task draft as non-actionable (never a colliding local:<rowid>)', async () => {
    const exec = createSearchTasksExecutor({
      vectorSearch: vi.fn(async () => [
        {
          id: 1,
          description: 'Extraction candidate',
          status: 'active',
          similarity: 0.88,
          match_type: 'vector',
          relevance_score: null,
          source: 'staged_task' as const,
          backendId: null
        }
      ])
    })
    const out = await exec({ query: 'x' }, ctx())
    expect(out).toContain('Extraction candidate')
    expect(out).toContain('draft — not yet saved, cannot be modified')
    // A staged rowid must never be emitted as local:1 — it would address action_item 1.
    expect(out).not.toContain('local:1')
    expect(out).not.toContain('id: 1')
  })

  it('includes completed when include_completed=true', async () => {
    const exec = createSearchTasksExecutor({ vectorSearch: vi.fn(async () => results) })
    const out = await exec({ query: 'x', include_completed: true }, ctx())
    expect(out).toContain('[x] Done thing')
  })

  it('empty results → no-tasks message', async () => {
    const exec = createSearchTasksExecutor({ vectorSearch: vi.fn(async () => []) })
    expect(await exec({ query: 'zzz' }, ctx())).toContain('No tasks found matching "zzz"')
  })
})

// --- get_action_items --------------------------------------------------------

describe('get_action_items', () => {
  it('lists tasks and passes completed/limit/offset through', async () => {
    const getItems = vi.fn(async () => [action({ description: 'A', backendId: 'ba' })])
    const exec = createGetActionItemsExecutor({ getItems })
    const out = await exec({ completed: false, limit: 10, offset: 5 }, ctx())
    expect(getItems).toHaveBeenCalledWith({ completed: false, limit: 10, offset: 5 })
    expect(out).toContain('Found 1 task(s):')
    expect(out).toContain('1. [ ] A (id: ba, due: none)')
  })

  it('empty → no matching tasks', async () => {
    const exec = createGetActionItemsExecutor({ getItems: vi.fn(async () => []) })
    expect(await exec({}, ctx())).toBe('No matching tasks found.')
  })

  it('rejects a malformed due_start_date', async () => {
    const exec = createGetActionItemsExecutor({ getItems: vi.fn(async () => []) })
    const out = await exec({ due_start_date: 'not-a-date' }, ctx())
    expect(out).toContain('Error: due_start_date must be ISO format')
  })

  it('filters by due-date range in-memory', async () => {
    const items = [
      action({ description: 'soon', dueAt: Date.parse('2026-02-01T00:00:00Z') }),
      action({ description: 'later', dueAt: Date.parse('2026-06-01T00:00:00Z') })
    ]
    const exec = createGetActionItemsExecutor({ getItems: vi.fn(async () => items) })
    const out = await exec(
      { due_start_date: '2026-01-01T00:00:00Z', due_end_date: '2026-03-01T00:00:00Z' },
      ctx()
    )
    expect(out).toContain('soon')
    expect(out).not.toContain('later')
  })
})

// --- create_action_item ------------------------------------------------------

describe('create_action_item', () => {
  it('requires a description', async () => {
    const exec = createCreateActionItemExecutor({ createTask: vi.fn(async () => action({})) })
    expect(await exec({}, ctx())).toBe('Error: description is required')
  })

  it('creates with parsed due date and confirms', async () => {
    const createTask = vi.fn(async () => action({}))
    const exec = createCreateActionItemExecutor({ createTask })
    const out = await exec({ description: 'Call Mom', due_at: '2026-05-01T17:00:00-04:00' }, ctx())
    expect(createTask).toHaveBeenCalledWith({
      description: 'Call Mom',
      dueAt: Date.parse('2026-05-01T17:00:00-04:00'),
      conversationId: null,
      source: 'omi'
    })
    expect(out).toBe('OK: task "Call Mom" created')
  })

  it('rejects a malformed due_at before writing', async () => {
    const createTask = vi.fn(async () => action({}))
    const exec = createCreateActionItemExecutor({ createTask })
    expect(await exec({ description: 'x', due_at: 'soon-ish' }, ctx())).toContain(
      'Error: due_at must be ISO format'
    )
    expect(createTask).not.toHaveBeenCalled()
  })
})

// --- parseTaskToolId (the shared id parser realResolveTask + the e2e test use) ---

describe('parseTaskToolId', () => {
  it('resolves a well-formed local:<rowid> handle by rowid', () => {
    expect(parseTaskToolId('local:5')).toEqual({ by: 'rowid', rowid: 5 })
    expect(parseTaskToolId('local:42')).toEqual({ by: 'rowid', rowid: 42 })
  })

  it('treats a backendId as a backendId lookup', () => {
    expect(parseTaskToolId('srv-abc')).toEqual({ by: 'backendId', backendId: 'srv-abc' })
  })

  it('treats a BARE numeric rowid (no local: prefix) as a backendId — never a rowid', () => {
    // This is the old buggy handle search_tasks used to emit; it must NOT resolve by
    // rowid now, or it could hit an unrelated row.
    expect(parseTaskToolId('42')).toEqual({ by: 'backendId', backendId: '42' })
  })

  it('falls through to backendId for a malformed local: suffix (empty / non-integer / negative / zero)', () => {
    // Never mis-resolve to rowid 0 or a wrong row — the theoretical-misparse guard.
    expect(parseTaskToolId('local:')).toEqual({ by: 'backendId', backendId: 'local:' })
    expect(parseTaskToolId('local:abc')).toEqual({ by: 'backendId', backendId: 'local:abc' })
    expect(parseTaskToolId('local:1.5')).toEqual({ by: 'backendId', backendId: 'local:1.5' })
    expect(parseTaskToolId('local:-5')).toEqual({ by: 'backendId', backendId: 'local:-5' })
    expect(parseTaskToolId('local:0')).toEqual({ by: 'backendId', backendId: 'local:0' })
  })
})

// --- update_action_item ------------------------------------------------------

describe('update_action_item', () => {
  const mutate = (task: ActionItemRecord | null) => ({
    resolveTask: vi.fn(async () => task),
    toggleTask: vi.fn(async () => {}),
    updateTask: vi.fn(async () => {}),
    deleteTask: vi.fn(async () => {})
  })

  it('requires action_item_id', async () => {
    const exec = createUpdateActionItemExecutor(mutate(action({})))
    expect(await exec({}, ctx())).toBe('Error: action_item_id is required')
  })

  it('not found → error string', async () => {
    const exec = createUpdateActionItemExecutor(mutate(null))
    expect(await exec({ action_item_id: 'nope' }, ctx())).toBe(
      "Error: task not found with id 'nope'"
    )
  })

  it('applies description/due via updateTask and completion via toggleTask', async () => {
    const d = mutate(action({ backendId: 'b1', description: 'old' }))
    const exec = createUpdateActionItemExecutor(d)
    const out = await exec(
      { action_item_id: 'b1', description: 'new', due_at: '2026-05-01T00:00:00Z', completed: true },
      ctx()
    )
    expect(d.updateTask).toHaveBeenCalledWith('b1', {
      description: 'new',
      dueAt: Date.parse('2026-05-01T00:00:00Z')
    })
    expect(d.toggleTask).toHaveBeenCalledWith('b1', true)
    expect(out).toBe("OK: task 'old' updated")
  })

  it('rejects an empty/whitespace description instead of blanking the task', async () => {
    for (const description of ['', '   ']) {
      const d = mutate(action({ backendId: 'b1', description: 'keep me' }))
      const exec = createUpdateActionItemExecutor(d)
      const out = await exec({ action_item_id: 'b1', description }, ctx())
      expect(out).toBe('Error: description cannot be empty')
      expect(d.updateTask).not.toHaveBeenCalled()
    }
  })

  it('trims a provided description before updating', async () => {
    const d = mutate(action({ backendId: 'b1', description: 'old' }))
    const exec = createUpdateActionItemExecutor(d)
    await exec({ action_item_id: 'b1', description: '  tidy  ' }, ctx())
    expect(d.updateTask).toHaveBeenCalledWith('b1', { description: 'tidy' })
  })

  it('resolves a local:<rowid> handle and writes against the task backendId', async () => {
    const d = mutate(action({ id: 5, backendId: 'b1', description: 'old' }))
    const exec = createUpdateActionItemExecutor(d)
    await exec({ action_item_id: 'local:5', description: 'new' }, ctx())
    expect(d.resolveTask).toHaveBeenCalledWith('local:5')
    // The write targets the RESOLVED backendId, never the raw local: handle.
    expect(d.updateTask).toHaveBeenCalledWith('b1', { description: 'new' })
  })

  it('unsynced task (no backendId) → honest error, no silent no-op write', async () => {
    const d = mutate(action({ backendId: null, description: 'pending' }))
    const exec = createUpdateActionItemExecutor(d)
    const out = await exec({ action_item_id: 'local:5', description: 'new' }, ctx())
    expect(out).toContain("hasn't finished syncing")
    expect(d.updateTask).not.toHaveBeenCalled()
    expect(d.toggleTask).not.toHaveBeenCalled()
  })
})

// --- complete_task -----------------------------------------------------------

describe('complete_task', () => {
  const mutate = (task: ActionItemRecord | null) => ({
    resolveTask: vi.fn(async () => task),
    toggleTask: vi.fn(async () => {}),
    updateTask: vi.fn(async () => {}),
    deleteTask: vi.fn(async () => {})
  })

  it('requires task_id', async () => {
    const exec = createCompleteTaskExecutor(mutate(action({})))
    expect(await exec({}, ctx())).toBe('Error: task_id is required')
  })

  it('not found → Mac error', async () => {
    const exec = createCompleteTaskExecutor(mutate(null))
    expect(await exec({ task_id: 'x' }, ctx())).toBe("Error: task not found with id 'x'")
  })

  it('already completed → OK-already string, no toggle', async () => {
    const d = mutate(action({ description: 'Done', completed: true }))
    const exec = createCompleteTaskExecutor(d)
    expect(await exec({ task_id: 'b1' }, ctx())).toBe("OK: task 'Done' is already completed")
    expect(d.toggleTask).not.toHaveBeenCalled()
  })

  it('completes and confirms', async () => {
    const d = mutate(action({ description: 'Do it', completed: false }))
    const exec = createCompleteTaskExecutor(d)
    expect(await exec({ task_id: 'b1' }, ctx())).toBe("OK: task 'Do it' marked as completed")
    expect(d.toggleTask).toHaveBeenCalledWith('b1', true)
  })

  it('resolves a local:<rowid> handle and toggles the task backendId', async () => {
    const d = mutate(action({ id: 5, backendId: 'b1', description: 'Do it', completed: false }))
    const exec = createCompleteTaskExecutor(d)
    await exec({ task_id: 'local:5' }, ctx())
    expect(d.toggleTask).toHaveBeenCalledWith('b1', true)
  })

  it('unsynced task (no backendId) → honest error, no toggle', async () => {
    const d = mutate(action({ backendId: null, description: 'pending', completed: false }))
    const exec = createCompleteTaskExecutor(d)
    const out = await exec({ task_id: 'local:5' }, ctx())
    expect(out).toContain("hasn't finished syncing")
    expect(d.toggleTask).not.toHaveBeenCalled()
  })
})

// --- delete_task -------------------------------------------------------------

describe('delete_task', () => {
  const mutate = (task: ActionItemRecord | null) => ({
    resolveTask: vi.fn(async () => task),
    toggleTask: vi.fn(async () => {}),
    updateTask: vi.fn(async () => {}),
    deleteTask: vi.fn(async () => {})
  })

  it('requires task_id', async () => {
    const exec = createDeleteTaskExecutor(mutate(action({})))
    expect(await exec({}, ctx())).toBe('Error: task_id is required')
  })

  it('not found → Mac error', async () => {
    const exec = createDeleteTaskExecutor(mutate(null))
    expect(await exec({ task_id: 'x' }, ctx())).toBe("Error: task not found with id 'x'")
  })

  it('deletes and confirms', async () => {
    const d = mutate(action({ description: 'Trash me' }))
    const exec = createDeleteTaskExecutor(d)
    expect(await exec({ task_id: 'b1' }, ctx())).toBe("OK: task 'Trash me' deleted")
    expect(d.deleteTask).toHaveBeenCalledWith('b1')
  })

  it('resolves a local:<rowid> handle and deletes the task backendId', async () => {
    const d = mutate(action({ id: 5, backendId: 'b1', description: 'Trash me' }))
    const exec = createDeleteTaskExecutor(d)
    await exec({ task_id: 'local:5' }, ctx())
    expect(d.deleteTask).toHaveBeenCalledWith('b1')
  })

  it('unsynced task (no backendId) → honest error, no delete', async () => {
    const d = mutate(action({ backendId: null, description: 'pending' }))
    const exec = createDeleteTaskExecutor(d)
    const out = await exec({ task_id: 'local:5' }, ctx())
    expect(out).toContain("hasn't finished syncing")
    expect(d.deleteTask).not.toHaveBeenCalled()
  })
})

// --- registry wiring ---------------------------------------------------------

describe('Tier-A tools are registered + serviceable', () => {
  const names = [
    'semantic_search',
    'search_tasks',
    'get_action_items',
    'create_action_item',
    'update_action_item',
    'complete_task',
    'delete_task'
  ]

  it('every Tier-A tool is in the default registry and the serviceable allowlist', () => {
    for (const n of names) {
      expect(defaultProductToolExecutors.has(n)).toBe(true)
      expect(WINDOWS_SERVICEABLE_PRODUCT_TOOLS.has(n)).toBe(true)
    }
  })

  it('does NOT register load_skill (answered in-process by the extension) or search_screen_history', () => {
    expect(defaultProductToolExecutors.has('load_skill')).toBe(false)
    expect(defaultProductToolExecutors.has('search_screen_history')).toBe(false)
  })
})
