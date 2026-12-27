// Sync-engine behavior tests. The engine is hermetic here: `electron` (net.fetch +
// BrowserWindow) and the storage wrappers (`../ipc/db`, a native better-sqlite3
// module that can't load under plain-node vitest) are mocked; the REAL
// core/session drives the epoch guard. Covers the ported Mac behaviors: local-first
// reads → throttled census-based background sync, reconcile hard-delete (+
// empty-guard + throttle), optimistic create/toggle/update/delete (markSynced /
// revert / keep-local), the FIX-ii deletion listener, and retryUnsynced.
import { readFileSync } from 'node:fs'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ActionItemRecord } from '../../shared/types'

// --- Hoisted mocks -----------------------------------------------------------
const h = vi.hoisted(() => {
  const jsonResponse = (
    data: unknown,
    ok = true,
    status = 200,
    headers: Record<string, string> = {}
  ): unknown => ({
    ok,
    status,
    headers: new Headers(headers),
    json: async () => data
  })
  // One bucket of the ID census, as the backend answers the requested URL.
  const censusResponse = (url: string, ids: unknown, headers?: Record<string, string>): unknown =>
    jsonResponse({ ids, completed_scope: url.includes('completed=true') }, true, 200, headers)
  // Mutable app_meta store keyed by flag name. A holder object (not a reassigned
  // binding) so the getAppMeta implementation below always reads the current
  // values across tests.
  const appMeta = { values: { tasksFullSyncCompleted_v3_u1: '1' } as Record<string, string> }
  return {
    jsonResponse,
    censusResponse,
    // Routed by HTTP method; individual tests override for failures/echoes.
    serverItems: [] as unknown[],
    // The ID census (GET /v1/action-items/ids?completed=…) per bucket.
    censusIncomplete: [] as string[],
    censusCompleted: [] as string[],
    // Per-id document store for GET /v1/action-items/{id} (census diff fetches).
    itemsById: {} as Record<string, Record<string, unknown>>,
    netFetch: vi.fn(),
    // storage wrappers
    getLocalActionItems: vi.fn((): ActionItemRecord[] => []),
    getFilteredActionItems: vi.fn((): ActionItemRecord[] => []),
    getSyncedActionItemIds: vi.fn((): { backendId: string; completed: boolean }[] => []),
    getUnsyncedActionItems: vi.fn((): ActionItemRecord[] => []),
    insertLocalActionItem: vi.fn(),
    updateCompletionStatus: vi.fn(),
    updateActionItemFields: vi.fn(),
    pending: [] as unknown[],
    deleteActionItemByBackendId: vi.fn((_backendId: string): number[] => []),
    markSyncedActionItem: vi.fn(() => ({ merged: false, keptId: 0 })),
    syncTaskActionItems: vi.fn(() => ({ skipped: 0, adopted: 0, inserted: 0, updated: 0 })),
    appMeta,
    getAppMeta: vi.fn((key: string): string | null => appMeta.values[key] ?? null),
    setAppMeta: vi.fn((key: string, value: string) => {
      appMeta.values[key] = value
    }),
    // Event-driven promotion trigger (create.ts) — mocked so the engine's toggle/
    // delete promote calls are observable without pulling create's real deps.
    promoteIfNeeded: vi.fn(async () => {}),
    // `tasks:changed` broadcast spy — a fake window's webContents.send.
    send: vi.fn(),
    // 429-degraded signal — the completed-reconcile guard. Default: healthy.
    isBackendDegraded: vi.fn(() => false)
  }
})

vi.mock('electron', () => ({
  net: { fetch: h.netFetch },
  BrowserWindow: {
    getAllWindows: () => [{ isDestroyed: () => false, webContents: { send: h.send } }]
  }
}))

vi.mock('../ipc/db', () => ({
  getLocalActionItems: h.getLocalActionItems,
  getFilteredActionItems: h.getFilteredActionItems,
  getSyncedActionItemIds: h.getSyncedActionItemIds,
  getUnsyncedActionItems: h.getUnsyncedActionItems,
  insertLocalActionItem: h.insertLocalActionItem,
  updateCompletionStatus: h.updateCompletionStatus,
  updateActionItemFields: h.updateActionItemFields,
  // Waiting edits run against the real store in taskPendingEdits.test.ts; here one edit
  // waits from the save until the server takes it.
  savePendingEdits: (_uid: string, backendId: string, edit: Record<string, unknown>) => {
    h.pending = Object.entries(edit).map(([field, value]) => ({
      backendId,
      field,
      value,
      base: 'from server', // what backendItem() holds
      inDoubt: null
    }))
  },
  getPendingEdits: () => h.pending,
  markEditSent: () => {},
  answerEdit: () => (h.pending = []),
  dropPendingEdit: () => (h.pending = []),
  deleteActionItemByBackendId: h.deleteActionItemByBackendId,
  markSyncedActionItem: h.markSyncedActionItem,
  syncTaskActionItems: h.syncTaskActionItems,
  getAppMeta: h.getAppMeta,
  setAppMeta: h.setAppMeta
}))

vi.mock('../assistants/tasks/create', () => ({ promoteIfNeeded: h.promoteIfNeeded }))
// The REAL core/session (used here) also imports noteBackendStatus from this
// module and calls it after every fetch — mock it as a no-op so the shared module
// mock doesn't strip it out and break session.ts's apiFetch.
vi.mock('../observability/backendDegraded', () => ({
  isBackendDegraded: h.isBackendDegraded,
  noteBackendStatus: vi.fn()
}))

// Firebase-ish token: payload decodes to a uid (used only to key the full-sync flag).
const TOKEN = `x.${Buffer.from(JSON.stringify({ user_id: 'u1' })).toString('base64')}.y`
const SESSION = {
  apiBase: 'https://api.example',
  desktopApiBase: 'https://desktop.example',
  token: TOKEN
}

// The backend's own answer for a task that does not exist.
const NOT_FOUND = { detail: 'Action item not found' }

const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0))

function backendItem(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'b1',
    description: 'from server',
    completed: false,
    created_at: '2024-01-01T00:00:00Z',
    updated_at: '2024-01-01T00:00:00Z',
    ...over
  }
}

// Default net.fetch: GET serves the census buckets, per-id documents, and the
// legacy full listing; writes echo a plausible item.
function defaultRoute(): void {
  h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
    const method = init?.method ?? 'GET'
    const u = String(url)
    if (method === 'GET') {
      if (u.includes('/v1/action-items/ids')) {
        return h.censusResponse(
          u,
          u.includes('completed=true') ? h.censusCompleted : h.censusIncomplete
        )
      }
      const byId = u.match(/\/v1\/action-items\/([^/?]+)$/)
      if (byId) {
        const item = h.itemsById[byId[1]]
        return item ? h.jsonResponse(item) : h.jsonResponse(NOT_FOUND, false, 404)
      }
      return h.jsonResponse({ action_items: h.serverItems, has_more: false })
    }
    if (method === 'POST') return h.jsonResponse(backendItem({ id: 'srv-new' }))
    if (method === 'PATCH') return h.jsonResponse(backendItem({ completed: true }))
    if (method === 'DELETE') return h.jsonResponse({}, true, 204)
    return h.jsonResponse({})
  })
}

// Request classifiers shared by the cost-guard tests.
type Call = [url: string, init: { method?: string } | undefined]
const asCalls = (calls: unknown[][]): Call[] => calls as Call[]
const methodOf = (c: Call): string => c[1]?.method ?? 'GET'
const urlOf = (c: Call): string => String(c[0])
const listingCalls = (): Call[] =>
  asCalls(h.netFetch.mock.calls).filter(
    (c) => methodOf(c) === 'GET' && urlOf(c).includes('/v1/action-items?')
  )
const censusCalls = (): Call[] =>
  asCalls(h.netFetch.mock.calls).filter(
    (c) => methodOf(c) === 'GET' && urlOf(c).includes('/v1/action-items/ids')
  )
const byIdCalls = (): Call[] =>
  asCalls(h.netFetch.mock.calls).filter(
    (c) => methodOf(c) === 'GET' && /\/v1\/action-items\/[^/?]+$/.test(urlOf(c))
  )

// Each test gets a fresh engine + session module pair (module-scoped state:
// lastReconcileAt, retrying, in-flight promises, deletionListener).
async function freshEngine(): Promise<{
  engine: typeof import('./taskSyncEngine')
  session: typeof import('../assistants/core/session')
}> {
  vi.resetModules()
  const session = await import('../assistants/core/session')
  const engine = await import('./taskSyncEngine')
  session.setBackendSession(SESSION)
  return { engine, session }
}

beforeEach(() => {
  vi.clearAllMocks()
  h.serverItems = [backendItem()]
  h.censusIncomplete = []
  h.censusCompleted = []
  h.itemsById = {}
  h.pending = []
  h.appMeta.values = { tasksFullSyncCompleted_v3_u1: '1' } // full-sync flag set by default
  h.getLocalActionItems.mockReturnValue([])
  h.getSyncedActionItemIds.mockReturnValue([])
  h.deleteActionItemByBackendId.mockReturnValue([])
  h.isBackendDegraded.mockReturnValue(false)
  defaultRoute()
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  vi.spyOn(console, 'log').mockImplementation(() => {})
})

afterEach(() => vi.restoreAllMocks())

describe('reads + throttled background sync (local-first)', () => {
  it('listIncomplete returns local rows immediately, then the background sync lands new backend rows', async () => {
    const local = [{ id: 1, description: 'local' } as unknown as ActionItemRecord]
    h.getLocalActionItems.mockReturnValue(local)
    h.censusIncomplete = ['b1']
    h.itemsById = { b1: backendItem({ id: 'b1' }) }
    const { engine } = await freshEngine()

    const rows = engine.listIncomplete()
    expect(rows).toBe(local) // instant local read
    expect(h.getLocalActionItems).toHaveBeenCalledWith({
      completed: false,
      limit: undefined,
      offset: undefined
    })

    await engine.scheduleBackgroundSync() // await the background run
    // Census diff: b1 is new locally → per-id GET → synced.
    expect(byIdCalls().map((c) => urlOf(c))).toEqual(['https://api.example/v1/action-items/b1'])
    expect(h.syncTaskActionItems).toHaveBeenCalledTimes(1)
    const items = (h.syncTaskActionItems.mock.calls[0] as unknown[])[0]
    expect(items).toEqual([
      expect.objectContaining({ backendId: 'b1', description: 'from server', completed: false })
    ])
  })

  it('is a local-only no-op with no session (never touches the network)', async () => {
    const { engine, session } = await freshEngine()
    session.setBackendSession(null)

    engine.listIncomplete()
    await engine.scheduleBackgroundSync()

    expect(h.netFetch).not.toHaveBeenCalled()
    expect(h.syncTaskActionItems).not.toHaveBeenCalled()
  })

  // Regression: a sync that changes nothing MUST NOT emit `tasks:changed`. The
  // renderer re-reads on that event, and pre-fix every read kicked another sync —
  // an unconditional broadcast turns steady state into an unbounded polling loop.
  it('a steady-state no-op sync fetches no documents and stays silent', async () => {
    h.censusIncomplete = ['b1']
    h.getSyncedActionItemIds.mockReturnValue([{ backendId: 'b1', completed: false }])
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    expect(byIdCalls()).toHaveLength(0) // matching census → zero document reads
    expect(h.syncTaskActionItems).not.toHaveBeenCalled()
    expect(h.send).not.toHaveBeenCalledWith('tasks:changed')
  })

  it('broadcasts tasks:changed when the sync actually changes a row', async () => {
    h.censusIncomplete = ['b1']
    h.itemsById = { b1: backendItem({ id: 'b1' }) }
    h.syncTaskActionItems.mockReturnValue({ skipped: 0, adopted: 0, inserted: 1, updated: 0 })
    const { engine } = await freshEngine()
    await engine.scheduleBackgroundSync()
    expect(h.send).toHaveBeenCalledWith('tasks:changed')
  })

  it('throttles: one background sync per 5-minute window however many reads ask', async () => {
    const t0 = 1_700_000_000_000
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(t0)
    h.censusIncomplete = ['b1']
    h.getSyncedActionItemIds.mockReturnValue([{ backendId: 'b1', completed: false }])
    const { engine } = await freshEngine()

    engine.listIncomplete()
    engine.listCompleted()
    engine.dashboardSlices()
    await engine.scheduleBackgroundSync()
    expect(censusCalls()).toHaveLength(2) // exactly one census round (one per bucket)

    nowSpy.mockReturnValue(t0 + 60_000) // +1 min: reads are throttled away
    engine.listIncomplete()
    engine.listCompleted()
    await engine.scheduleBackgroundSync()
    expect(censusCalls()).toHaveLength(2)

    nowSpy.mockReturnValue(t0 + 5 * 60_000 + 1) // past the window
    await engine.scheduleBackgroundSync()
    expect(censusCalls()).toHaveLength(4) // second round
  })

  it('dedupes: concurrent schedule calls share the one in-flight run', async () => {
    h.censusIncomplete = ['b1']
    h.itemsById = { b1: backendItem({ id: 'b1' }) }
    const { engine } = await freshEngine()
    const a = engine.scheduleBackgroundSync()
    const b = engine.scheduleBackgroundSync()
    await Promise.all([a, b])
    expect(censusCalls()).toHaveLength(2)
  })
})

describe('local tasks missing from the census', () => {
  const local = (...ids: string[]): void => {
    h.getSyncedActionItemIds.mockReturnValue(ids.map((id) => ({ backendId: id, completed: false })))
  }
  const deletedIds = (): string[] => h.deleteActionItemByBackendId.mock.calls.map((c) => c[0])
  /** Answer the census with `census` and every other request as usual. */
  const routeCensus = (census: (url: string) => unknown): void => {
    const usual = h.netFetch.getMockImplementation()!
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) =>
      String(url).includes('/v1/action-items/ids') ? census(String(url)) : usual(url, init)
    )
  }

  it('deletes a task the backend confirms is gone, in either bucket, and evicts it (FIX ii)', async () => {
    h.censusIncomplete = ['b1']
    h.getSyncedActionItemIds.mockReturnValue([
      { backendId: 'b1', completed: false },
      { backendId: 'gone', completed: false },
      { backendId: 'gone-done', completed: true }
    ])
    h.deleteActionItemByBackendId.mockImplementation((id) => (id === 'gone' ? [42] : [77]))
    const { engine } = await freshEngine()
    const evicted: unknown[] = []
    engine.setTaskDeletionListener((d) => evicted.push(...d))

    await engine.scheduleBackgroundSync()

    expect(deletedIds()).toEqual(['gone', 'gone-done'])
    expect(evicted).toEqual([
      { source: 'action_item', id: 42 },
      { source: 'action_item', id: 77 }
    ])
    expect(h.send).toHaveBeenCalledWith('tasks:changed')
  })

  it('an empty census deletes only what the backend confirms is gone', async () => {
    local('live', 'gone')
    h.itemsById = { live: backendItem({ id: 'live' }) }
    const { engine } = await freshEngine()
    await engine.scheduleBackgroundSync()
    expect(deletedIds()).toEqual(['gone'])
  })

  it('keeps and updates a task another device reopened between the two reads', async () => {
    // Completed when the open bucket was read, open again when the completed one was.
    h.getSyncedActionItemIds.mockReturnValue([{ backendId: 'reopened', completed: true }])
    h.itemsById = { reopened: backendItem({ id: 'reopened', completed: false }) }
    h.syncTaskActionItems.mockReturnValue({ skipped: 0, adopted: 0, inserted: 0, updated: 1 })
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    expect(deletedIds()).toEqual([])
    expect((h.syncTaskActionItems.mock.calls[0] as unknown[])[0]).toEqual([
      expect.objectContaining({ backendId: 'reopened', completed: false })
    ])
    expect(h.send).toHaveBeenCalledWith('tasks:changed')
  })

  it.each([
    ['a server error', async () => h.jsonResponse({}, false, 503)],
    ['a locked task', async () => h.jsonResponse({ detail: 'paid plan required' }, false, 402)],
    [
      'a 404 that is not about the task',
      async () => h.jsonResponse({ detail: 'Not Found' }, false, 404)
    ],
    ['a 404 with no readable body', async () => h.jsonResponse(null, false, 404)],
    ['no connection', async () => Promise.reject(new TypeError('net offline'))]
  ])('keeps a missing task when its check ends in %s', async (_name, answer) => {
    local('unknown')
    const usual = h.netFetch.getMockImplementation()!
    h.netFetch.mockImplementation((url: string, init?: { method?: string }) =>
      String(url).endsWith('/unknown') ? answer() : usual(url, init)
    )
    const { engine } = await freshEngine()
    await engine.scheduleBackgroundSync()
    expect(byIdCalls().length).toBeGreaterThan(0)
    expect(deletedIds()).toEqual([])
  })

  it('checks at most 50 missing tasks per sync and the rest on the next one', async () => {
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(1_700_000_000_000)
    let rows = Array.from({ length: 51 }, (_, i) => `gone${i}`)
    h.getSyncedActionItemIds.mockImplementation(() =>
      rows.map((id) => ({ backendId: id, completed: false }))
    )
    h.deleteActionItemByBackendId.mockImplementation((id) => {
      rows = rows.filter((row) => row !== id)
      return [1]
    })
    const { engine } = await freshEngine()
    await engine.scheduleBackgroundSync()
    expect(byIdCalls()).toHaveLength(50)
    expect(rows).toEqual(['gone50'])

    nowSpy.mockReturnValue(1_700_000_000_000 + 5 * 60_000 + 1)
    await engine.scheduleBackgroundSync()
    expect(rows).toEqual([])
  })

  it('does not check a live task again on the next sync', async () => {
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(1_700_000_000_000)
    local('live')
    h.itemsById = { live: backendItem({ id: 'live' }) }
    const { engine } = await freshEngine()
    await engine.scheduleBackgroundSync()
    nowSpy.mockReturnValue(1_700_000_000_000 + 5 * 60_000 + 1)
    await engine.scheduleBackgroundSync()
    expect(byIdCalls()).toHaveLength(1)
  })

  it('checks nothing in the 429-degraded state', async () => {
    local('gone')
    h.isBackendDegraded.mockReturnValue(true)
    const { engine } = await freshEngine()
    await engine.scheduleBackgroundSync()
    expect(deletedIds()).toEqual([])
  })

  it('stops when the account changes during a check', async () => {
    local('gone')
    const { engine, session } = await freshEngine()
    h.netFetch.mockImplementation(async (url: string) => {
      if (String(url).includes('/v1/action-items/ids')) return h.censusResponse(String(url), [])
      session.setBackendSession(null)
      return h.jsonResponse(NOT_FOUND, false, 404)
    })
    await engine.scheduleBackgroundSync()
    expect(deletedIds()).toEqual([])
  })

  // A census that may not list every task proves nothing missing: no checks, no deletes.
  it.each([
    ['failed', (): unknown => h.jsonResponse({}, false, 503)],
    [
      'partial',
      (u: string): unknown => h.censusResponse(u, ['b1'], { 'X-Omi-List-Truncated': 'true' })
    ],
    ['without a list', (u: string): unknown => h.censusResponse(u, undefined)],
    ['not an object', (): unknown => h.jsonResponse(null)],
    ['with an id that is not text', (u: string): unknown => h.censusResponse(u, ['b1', 7])],
    ['with an empty id', (u: string): unknown => h.censusResponse(u, ['b1', ''])],
    [
      'for the other bucket',
      (u: string): unknown =>
        h.jsonResponse({ ids: ['b1'], completed_scope: !u.includes('completed=true') })
    ],
    ['for no bucket', (): unknown => h.jsonResponse({ ids: ['b1'] })]
  ])('refuses a census that is %s', async (_name, census) => {
    for (const run of ['scheduleBackgroundSync', 'reconcile'] as const) {
      h.netFetch.mockClear()
      h.syncTaskActionItems.mockClear()
      defaultRoute()
      routeCensus(census)
      local('b1', 'gone')
      const { engine } = await freshEngine()
      await engine[run]()
      expect(censusCalls()).toHaveLength(2)
      expect(byIdCalls()).toHaveLength(0)
      expect(deletedIds()).toEqual([])
    }
  })

  // The backend answers 503 for a bucket it could not list completely.
  const bucketDown = (completed: boolean): void =>
    routeCensus((u) =>
      u.includes(`completed=${completed}`)
        ? h.jsonResponse({}, false, 503)
        : h.censusResponse(u, completed ? h.censusIncomplete : h.censusCompleted)
    )
  const syncedIds = (): string[] =>
    h.syncTaskActionItems.mock.calls.flatMap((c) =>
      ((c as unknown[])[0] as { backendId: string }[]).map((i) => i.backendId)
    )
  const landed = { skipped: 0, adopted: 0, inserted: 1, updated: 0 }

  it.each([false, true])(
    'the first fill lands and is remembered while the completed=%s list answers 503',
    async (completed) => {
      const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(1_700_000_000_000)
      h.appMeta.values = {}
      h.syncTaskActionItems.mockReturnValue(landed)
      bucketDown(completed)
      const { engine } = await freshEngine()

      await engine.scheduleBackgroundSync()

      expect(syncedIds()).toContain('b1')
      expect(h.send).toHaveBeenCalledWith('tasks:changed')
      expect(JSON.parse(h.appMeta.values.tasksFullSyncCompleted_v3_u1).bucket).toBe('verify')

      h.netFetch.mockClear()
      nowSpy.mockReturnValue(1_700_000_000_000 + 5 * 60_000 + 1)
      await engine.scheduleBackgroundSync()
      expect(listingCalls()).toHaveLength(1) // the newest page, not another fill
    }
  )

  it('an explicit refresh shows its content while the ID list answers 503', async () => {
    h.syncTaskActionItems.mockReturnValue(landed)
    routeCensus(() => h.jsonResponse({}, false, 503))
    const { engine } = await freshEngine()
    await engine.reconcile()
    expect(syncedIds()).toContain('b1')
    expect(h.send).toHaveBeenCalledWith('tasks:changed')
  })

  it('only remembers a full listing after both buckets end, keeping rows received before interruption', async () => {
    const fixture = new URL(
      '../../../../../contracts/parity/wire_action_item.json',
      import.meta.url
    )
    const { cases } = JSON.parse(readFileSync(fixture, 'utf8')) as {
      cases: { payload: { id: string } }[]
    }
    const row = cases[0].payload
    const empty = { action_items: [], has_more: false }
    for (const [name, next, complete, extraRows] of [
      ['empty', h.jsonResponse(empty), true, 0],
      ['complete', h.jsonResponse({ action_items: [row], has_more: false }), true, 1],
      ['empty truncated', h.jsonResponse({ ...empty, has_more: true, truncated: true }), false, 0],
      ['unavailable', h.jsonResponse({}, false, 503), false, 0],
      [
        'partial',
        h.jsonResponse({ action_items: [row], has_more: true, truncated: true }),
        false,
        1
      ],
      ['header', h.jsonResponse(empty, true, 200, { 'X-Omi-List-Truncated': 'true' }), false, 0],
      ['empty with more', h.jsonResponse({ ...empty, has_more: true }), false, 0],
      ['missing list', h.jsonResponse({ has_more: false }), false, 0],
      ['missing end', h.jsonResponse({ action_items: [] }), false, 0]
    ] as const) {
      vi.clearAllMocks()
      h.appMeta.values = {}
      h.syncTaskActionItems.mockReturnValue(landed)
      h.netFetch.mockImplementation(async (url: string) => {
        if (url.includes('/ids')) return h.censusResponse(url, [])
        if (url.includes('completed=true')) return h.jsonResponse(empty)
        if (url.includes('offset=0'))
          return h.jsonResponse({ action_items: [backendItem()], has_more: true })
        return next
      })
      const { engine } = await freshEngine()
      await engine.scheduleBackgroundSync()
      expect(
        listingCalls().map((c) => new URL(urlOf(c)).searchParams.get('offset')),
        name
      ).toEqual(complete ? ['0', '1', '0'] : ['0', '1'])
      expect(syncedIds(), name).toEqual(extraRows ? ['b1', row.id] : ['b1'])
      expect(h.send, name).toHaveBeenCalledWith('tasks:changed')
      expect(
        h.setAppMeta.mock.calls.filter(
          ([key, value]) => key.startsWith('tasksFullSyncCompleted_') && value === '1'
        ),
        name
      ).toHaveLength(complete ? 1 : 0)
      expect(censusCalls(), name).toHaveLength(2)
    }
  })

  it.each([
    { competing: 0, cap: 4500, rounds: 12 },
    { competing: 10, cap: 4500, rounds: 12 },
    { competing: 10, cap: 2000, rounds: 18 }
  ])(
    'repairs 500 open and 4,500 done tasks with $competing competing reads and a $cap row cap',
    async ({ competing, cap, rounds }) => {
      h.appMeta.values = {}
      h.censusIncomplete = Array.from({ length: 500 }, (_, i) => `open-${i}`)
      h.censusCompleted = Array.from({ length: 4500 }, (_, i) => `done-${i}`)
      const all = [...h.censusIncomplete, ...h.censusCompleted]
      for (const id of h.censusCompleted.slice(cap))
        h.itemsById[id] = backendItem({ id, completed: true })
      // All IDs are already known. Only the page repair can refresh their contents.
      h.getSyncedActionItemIds.mockReturnValue(
        all.map((backendId) => ({
          backendId,
          completed: backendId.startsWith('done-')
        }))
      )
      const usual = h.netFetch.getMockImplementation()!
      let used = competing
      let refused = 0
      h.netFetch.mockImplementation(async (url: string, init) => {
        if (!url.includes('/v1/action-items?')) return usual(url, init)
        if (++used > 12) {
          refused++
          return h.jsonResponse({}, false, 429)
        }
        const q = new URL(url).searchParams
        const completed = q.get('completed') === 'true'
        const ids = completed ? h.censusCompleted.slice(0, cap) : h.censusIncomplete
        const offset = Number(q.get('offset'))
        const end = offset + Number(q.get('limit'))
        return h.jsonResponse({
          action_items: ids.slice(offset, end).map((id) => backendItem({ id, completed })),
          has_more: end < ids.length
        })
      })
      const now = vi.spyOn(Date, 'now')
      const { engine } = await freshEngine()
      for (let round = 0; round < rounds; round++) {
        now.mockReturnValue(1_700_000_000_000 + round * 300_001)
        const before = listingCalls().length
        const lookups = byIdCalls().length
        await engine.scheduleBackgroundSync()
        expect(byIdCalls().length - lookups).toBeLessThanOrEqual(200)
        if (round < rounds - 1 && cap === 2000)
          expect(h.appMeta.values.tasksFullSyncCompleted_v3_u1).not.toBe('1')
        expect(listingCalls().length - before).toBeLessThanOrEqual(5)
        expect(censusCalls()).toHaveLength(2 * (round + 1))
        if (round === 0) expect(syncedIds()).toEqual(all.slice(0, competing ? 200 : 500))
        used = 0
      }
      expect(refused).toBe(competing ? 1 : 0)
      expect(listingCalls()).toHaveLength(5 + cap / 100 + refused)
      expect(byIdCalls()).toHaveLength(4500 - cap)
      expect(syncedIds()).toEqual(all)
      expect(h.appMeta.values.tasksFullSyncCompleted_v3_u1).toBe('1')
    }
  )

  it('repairs a known task shifted behind the cursor, even across a restart and a failed read', async () => {
    h.appMeta.values = {}
    h.censusIncomplete = ['a', 'b', 'c', 'd', 'e', 'shifted', 'last']
    const usual = h.netFetch.getMockImplementation()!
    h.netFetch.mockImplementation(async (url: string, init) => {
      if (!url.includes('/v1/action-items?')) return usual(url, init)
      const q = new URL(url).searchParams
      const ids = q.get('completed') === 'true' ? [] : h.censusIncomplete
      const offset = Number(q.get('offset'))
      return h.jsonResponse({
        action_items: ids.slice(offset, offset + 1).map((id) => backendItem({ id })),
        has_more: offset + 1 < ids.length
      })
    })
    const localRows = () => h.censusIncomplete.map((backendId) => ({ backendId, completed: false }))
    h.getSyncedActionItemIds.mockReturnValue(localRows())
    const first = await freshEngine()
    await first.engine.scheduleBackgroundSync()
    expect(syncedIds()).toEqual(['a', 'b', 'c', 'd', 'e'])
    h.censusIncomplete.shift() // another device deleted the first task
    h.getSyncedActionItemIds.mockReturnValue(localRows())
    const second = await freshEngine()
    await second.engine.scheduleBackgroundSync()
    expect(syncedIds().at(-1)).toBe('last')
    expect(byIdCalls().map(urlOf)).toEqual([expect.stringContaining('/shifted')])
    expect(h.appMeta.values.tasksFullSyncCompleted_v3_u1).not.toBe('1')
    h.itemsById.shifted = backendItem({ id: 'shifted', description: 'edited elsewhere' })
    const third = await freshEngine()
    await third.engine.scheduleBackgroundSync()
    expect(syncedIds().at(-1)).toBe('shifted')
    expect(listingCalls()).toHaveLength(7)
    expect(h.appMeta.values.tasksFullSyncCompleted_v3_u1).toBe('1')
  })

  it('new and moved tasks arrive while the completed list answers 503; nothing is deleted', async () => {
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(1_700_000_000_000)
    h.censusIncomplete = ['new']
    h.getSyncedActionItemIds.mockReturnValue([
      { backendId: 'moved', completed: false },
      { backendId: 'gone', completed: false },
      { backendId: 'done', completed: true } // its bucket was not listed: not missing
    ])
    h.itemsById = {
      new: backendItem({ id: 'new' }),
      moved: backendItem({ id: 'moved', completed: true })
    }
    h.serverItems = [backendItem({ id: 'new-done', completed: true })]
    h.syncTaskActionItems.mockReturnValue(landed)
    bucketDown(true)
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    expect(syncedIds()).toEqual(['new', 'moved', 'new-done'])
    expect(h.send).toHaveBeenCalledWith('tasks:changed')
    expect(byIdCalls().some((c) => urlOf(c).endsWith('/done'))).toBe(false)
    expect(listingCalls()).toHaveLength(1)
    expect(urlOf(listingCalls()[0])).toContain('completed=true')
    expect(urlOf(listingCalls()[0])).toContain('start_date=')
    expect(deletedIds()).toEqual([])

    // A gone task is not looked up again until a complete round, which deletes it.
    const goneChecks = (): number => byIdCalls().filter((c) => urlOf(c).endsWith('/gone')).length
    nowSpy.mockReturnValue(1_700_000_000_000 + 5 * 60_000 + 1)
    await engine.scheduleBackgroundSync()
    expect(goneChecks()).toBe(1)

    routeCensus((u) => h.censusResponse(u, u.includes('completed=true') ? ['done'] : ['new']))
    nowSpy.mockReturnValue(1_700_000_000_000 + 10 * 60_000 + 2)
    await engine.scheduleBackgroundSync()
    expect(deletedIds()).toEqual(['gone'])
  })

  it.each([
    ['answers 503', (): unknown => h.jsonResponse({}, false, 503)],
    ['times out', (): unknown => Promise.reject(new DOMException('aborted', 'AbortError'))]
  ])('new tasks arrive while the open list %s', async (_name, down) => {
    h.serverItems = [backendItem({ id: 'new' })]
    h.syncTaskActionItems.mockReturnValue(landed)
    routeCensus((u) => (u.includes('completed=false') ? down() : h.censusResponse(u, [])))
    const { engine } = await freshEngine()
    await engine.scheduleBackgroundSync()
    expect(syncedIds()).toEqual(['new'])
    expect(urlOf(listingCalls()[0])).toContain('completed=false')
    expect(h.send).toHaveBeenCalledWith('tasks:changed')
  })
})

describe('optimistic create', () => {
  it('inserts locally, returns the row, and marks it synced on POST success', async () => {
    h.insertLocalActionItem.mockReturnValue({ id: 7 } as unknown as ActionItemRecord)
    const { engine } = await freshEngine()

    const rec = engine.createTask({ description: 'buy milk' })
    expect(rec).toEqual({ id: 7 })
    expect(h.insertLocalActionItem).toHaveBeenCalledWith(
      expect.objectContaining({ description: 'buy milk', source: 'manual', completed: false })
    )

    await flush()
    expect(h.markSyncedActionItem).toHaveBeenCalledWith(7, 'srv-new', expect.any(Number))
  })

  it('stays unsynced on POST failure (no revert, no markSynced)', async () => {
    h.insertLocalActionItem.mockReturnValue({ id: 7 } as unknown as ActionItemRecord)
    h.netFetch.mockImplementation(async () => h.jsonResponse({}, false, 500))
    const { engine } = await freshEngine()

    engine.createTask({ description: 'buy milk' })
    await flush()

    expect(h.markSyncedActionItem).not.toHaveBeenCalled()
    expect(h.deleteActionItemByBackendId).not.toHaveBeenCalled() // never reverted
  })
})

describe('optimistic toggle', () => {
  it('keeps the original open state when both complete and undo fail', async () => {
    const { engine } = await freshEngine()
    h.netFetch.mockResolvedValueOnce(h.jsonResponse({}, false, 503))
    h.netFetch.mockResolvedValueOnce(h.jsonResponse({}, false, 503))

    engine.toggleTask('b1', true)
    engine.toggleTask('b1', false)
    await flush()

    expect(h.netFetch).toHaveBeenCalledTimes(2)
    expect(h.updateCompletionStatus).toHaveBeenLastCalledWith('b1', false, expect.any(Number))
  })

  it('rolls back a failed undo to the successful completion', async () => {
    const { engine } = await freshEngine()
    h.netFetch.mockResolvedValueOnce(h.jsonResponse(backendItem({ completed: true })))
    h.netFetch.mockResolvedValueOnce(h.jsonResponse({}, false, 503))

    engine.toggleTask('b1', true)
    engine.toggleTask('b1', false)
    await flush()

    expect(h.syncTaskActionItems).not.toHaveBeenCalled() // no stale echo over the undo
    expect(h.updateCompletionStatus).toHaveBeenLastCalledWith('b1', true, expect.any(Number))
  })

  it('reverts the local completion when the PATCH fails', async () => {
    h.netFetch.mockImplementation(async (_u: string, init?: { method?: string }) => {
      if (init?.method === 'PATCH') return h.jsonResponse({}, false, 500)
      return h.jsonResponse({ action_items: [], has_more: false })
    })
    const { engine } = await freshEngine()

    engine.toggleTask('b1', true)
    expect(h.updateCompletionStatus).toHaveBeenCalledWith('b1', true, expect.any(Number)) // optimistic

    await flush()
    // Revert = set completion back to the previous value.
    expect(h.updateCompletionStatus).toHaveBeenLastCalledWith('b1', false, expect.any(Number))
    expect(h.updateCompletionStatus).toHaveBeenCalledTimes(2)
  })

  it('absorbs the server echo on PATCH success (no revert)', async () => {
    const { engine } = await freshEngine()

    engine.toggleTask('b1', true)
    await flush()

    expect(h.updateCompletionStatus).toHaveBeenCalledTimes(1) // no revert
    expect(h.syncTaskActionItems).toHaveBeenCalledTimes(1) // echo absorbed
  })
})

describe('optimistic update', () => {
  it('keeps the local edit when the PATCH fails (no revert)', async () => {
    h.netFetch.mockImplementation(async () => h.jsonResponse({}, false, 500))
    const { engine } = await freshEngine()

    engine.updateTask('b1', { description: 'edited' })
    expect(h.updateActionItemFields).toHaveBeenCalledWith(
      'b1',
      { description: 'edited' },
      expect.any(Number)
    )

    await flush()
    expect(h.updateActionItemFields).toHaveBeenCalledTimes(1) // not undone
  })
})

describe('optimistic delete', () => {
  it('hard-deletes locally, fires the deletion listener with the ids, and keeps the deletion on DELETE failure', async () => {
    h.deleteActionItemByBackendId.mockReturnValue([9])
    h.netFetch.mockImplementation(async () => h.jsonResponse({}, false, 500))
    const { engine } = await freshEngine()
    const listener = vi.fn()
    engine.setTaskDeletionListener(listener)

    engine.deleteTask('b1')
    expect(h.deleteActionItemByBackendId).toHaveBeenCalledWith('b1', 'user')
    expect(listener).toHaveBeenCalledWith([{ source: 'action_item', id: 9 }])

    await flush()
    // keep-local-deleted: nothing re-inserted, delete not retried/undone.
    expect(h.deleteActionItemByBackendId).toHaveBeenCalledTimes(1)
    expect(h.insertLocalActionItem).not.toHaveBeenCalled()
  })

  it('a background sync during an in-flight delete does not resurrect the row (passes the tombstone guard)', async () => {
    h.deleteActionItemByBackendId.mockReturnValue([9])
    // DELETE never resolves → the tombstone stays set while the sync runs.
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
      const method = init?.method ?? 'GET'
      const u = String(url)
      if (method === 'DELETE') return new Promise(() => {}) // hang forever
      if (u.includes('/v1/action-items/ids')) return h.censusResponse(String(url), ['b1'])
      return h.jsonResponse(backendItem({ id: 'b1' })) // the per-id census fetch
    })
    const { engine } = await freshEngine()
    engine.deleteTask('b1') // sets the tombstone
    await engine.scheduleBackgroundSync()
    // The sync's item fetch carries a guard that reports the deleted id as pending,
    // so the storage insert branch skips it (proven against a real DB in dbTasks.test).
    const lastSync = h.syncTaskActionItems.mock.calls.at(-1) as unknown as
      | [unknown, { isTombstoned?: (id: string) => boolean }]
      | undefined
    expect(lastSync?.[1]?.isTombstoned?.('b1')).toBe(true)
  })

  it('verify: a failed delete whose task is still on the server restores the row + signals failure', async () => {
    h.deleteActionItemByBackendId.mockReturnValue([9])
    h.netFetch.mockImplementation(async (_u: string, init?: { method?: string }) => {
      const method = init?.method ?? 'GET'
      if (method === 'DELETE') return h.jsonResponse({}, false, 429) // storm: delete rejected
      if (method === 'GET') return h.jsonResponse(backendItem({ id: 'b1' })) // still present
      return h.jsonResponse({})
    })
    const { engine } = await freshEngine()
    engine.deleteTask('b1')
    await flush()
    // Restored through the normal sync path…
    const restore = h.syncTaskActionItems.mock.calls.at(-1) as unknown as
      | [{ backendId: string }[], unknown]
      | undefined
    expect(restore?.[0]?.[0]?.backendId).toBe('b1')
    // …and the failure is surfaced (not silent), and the tombstone retired.
    expect(h.send).toHaveBeenCalledWith('tasks:opFailed', expect.objectContaining({ op: 'delete' }))
    expect(engine.__isTombstonedForTest('b1')).toBe(false)
  })

  it('verify: a failed delete whose task is GONE stays deleted and clears the tombstone', async () => {
    h.deleteActionItemByBackendId.mockReturnValue([9])
    h.netFetch.mockImplementation(async (_u: string, init?: { method?: string }) => {
      const method = init?.method ?? 'GET'
      if (method === 'DELETE') return h.jsonResponse({}, false, 429)
      if (method === 'GET') return h.jsonResponse({ detail: 'not found' }, false, 404) // gone
      return h.jsonResponse({})
    })
    const { engine } = await freshEngine()
    engine.deleteTask('b1')
    await flush()
    expect(h.syncTaskActionItems).not.toHaveBeenCalled() // no restore
    expect(h.send).not.toHaveBeenCalledWith('tasks:opFailed', expect.anything())
    expect(engine.__isTombstonedForTest('b1')).toBe(false) // guard cleared (delete stuck)
  })

  // MAJOR fix: when the DELETE AND the first verify GET are both inconclusive (429
  // storm), the delete must be RE-VERIFIED later — not left to silently resurrect at
  // TTL. Both later outcomes are exercised: still-present → restore + toast;
  // gone → stays deleted. Uses fake timers to cross the re-verify backoff.
  describe('inconclusive-delete re-verify (MAJOR)', () => {
    it('re-verifies a 429/429 delete and RESTORES + signals when it is later still present', async () => {
      vi.useFakeTimers()
      const rnd = vi.spyOn(Math, 'random').mockReturnValue(0) // deterministic backoff
      h.deleteActionItemByBackendId.mockReturnValue([9])
      let getCount = 0
      h.netFetch.mockImplementation(async (_u: string, init?: { method?: string }) => {
        const method = init?.method ?? 'GET'
        if (method === 'DELETE') return h.jsonResponse({}, false, 429)
        if (method === 'GET') {
          getCount++
          if (getCount === 1) return h.jsonResponse({}, false, 429) // first verify inconclusive
          return h.jsonResponse(backendItem({ id: 'b1' })) // re-verify: still present
        }
        return h.jsonResponse({})
      })
      const { engine } = await freshEngine()
      engine.deleteTask('b1')
      await vi.advanceTimersByTimeAsync(0) // DELETE 429 → verify 429 → schedule re-verify
      expect(engine.__isTombstonedForTest('b1')).toBe(true) // held, not resolved
      expect(h.send).not.toHaveBeenCalledWith('tasks:opFailed', expect.anything())

      await vi.advanceTimersByTimeAsync(16_000) // fire the re-verify (15s + jitter)
      expect(h.syncTaskActionItems).toHaveBeenCalled() // restored
      expect(h.send).toHaveBeenCalledWith(
        'tasks:opFailed',
        expect.objectContaining({ op: 'delete' })
      )
      expect(engine.__isTombstonedForTest('b1')).toBe(false)

      rnd.mockRestore()
      vi.useRealTimers()
    })

    it('re-verifies a 429/429 delete and STAYS deleted when it is later confirmed gone', async () => {
      vi.useFakeTimers()
      const rnd = vi.spyOn(Math, 'random').mockReturnValue(0)
      h.deleteActionItemByBackendId.mockReturnValue([9])
      let getCount = 0
      h.netFetch.mockImplementation(async (_u: string, init?: { method?: string }) => {
        const method = init?.method ?? 'GET'
        if (method === 'DELETE') return h.jsonResponse({}, false, 429)
        if (method === 'GET') {
          getCount++
          if (getCount === 1) return h.jsonResponse({}, false, 429) // inconclusive
          return h.jsonResponse({ detail: 'not found' }, false, 404) // re-verify: gone
        }
        return h.jsonResponse({})
      })
      const { engine } = await freshEngine()
      engine.deleteTask('b1')
      await vi.advanceTimersByTimeAsync(0)
      expect(engine.__isTombstonedForTest('b1')).toBe(true)

      await vi.advanceTimersByTimeAsync(16_000) // re-verify → 404
      expect(h.syncTaskActionItems).not.toHaveBeenCalled() // no restore
      expect(h.send).not.toHaveBeenCalledWith('tasks:opFailed', expect.anything())
      expect(engine.__isTombstonedForTest('b1')).toBe(false) // cleared, stays deleted

      rnd.mockRestore()
      vi.useRealTimers()
    })
  })

  it('resetPendingDeletes drops tombstones (cross-account hygiene on sign-out)', async () => {
    h.deleteActionItemByBackendId.mockReturnValue([9])
    // Keep the DELETE pending so the tombstone stays set.
    h.netFetch.mockImplementation(async (_u: string, init?: { method?: string }) => {
      if ((init?.method ?? 'GET') === 'DELETE') return new Promise(() => {})
      return h.jsonResponse({})
    })
    const { engine } = await freshEngine()
    engine.deleteTask('b1')
    expect(engine.__isTombstonedForTest('b1')).toBe(true)
    engine.resetPendingDeletes()
    expect(engine.__isTombstonedForTest('b1')).toBe(false)
  })
})

describe('retryUnsynced', () => {
  it('reuses the create key after a lost reply and restart, even for identical titles', async () => {
    const { engine } = await freshEngine()
    h.insertLocalActionItem.mockImplementationOnce((input) => ({ ...input, id: 7 }))
    h.netFetch.mockRejectedValueOnce(new Error('reply lost'))
    const row = engine.createTask({ description: 'same title' })
    await flush()
    expect(h.markSyncedActionItem).not.toHaveBeenCalled()

    const restarted = await freshEngine()
    h.getUnsyncedActionItems.mockReturnValueOnce([row, { ...row, id: 8 }])
    await restarted.engine.retryUnsynced()

    const keys = h.netFetch.mock.calls.map(([, init]) =>
      new Headers(init.headers).get('Idempotency-Key')
    )
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBe(keys[0])
    expect(keys[2]).toBeTruthy()
    expect(keys[2]).not.toBe(keys[0])
  })

  it('does not reuse a row key across accounts or a fresh database', async () => {
    const { engine, session } = await freshEngine()
    const row = { id: 7, createdAt: 123, description: 'same title' } as ActionItemRecord
    h.getUnsyncedActionItems.mockReturnValue([row])
    await engine.retryUnsynced()
    h.appMeta.values = {}
    await engine.retryUnsynced()
    const token = `x.${Buffer.from(JSON.stringify({ user_id: 'u2' })).toString('base64')}.y`
    session.setBackendSession({ ...SESSION, token })
    await engine.retryUnsynced()

    const keys = h.netFetch.mock.calls.map(([, init]) =>
      new Headers(init.headers).get('Idempotency-Key')
    )
    expect(new Set(keys).size).toBe(3)
  })

  it('re-POSTs each unsynced create and marks it synced', async () => {
    h.getUnsyncedActionItems.mockReturnValue([
      {
        id: 3,
        description: 'x',
        completed: false,
        dueAt: null,
        conversationId: null
      } as unknown as ActionItemRecord
    ])
    const { engine } = await freshEngine()

    await engine.retryUnsynced()

    const posts = h.netFetch.mock.calls.filter(
      (c) => (c[1] as { method?: string })?.method === 'POST'
    )
    expect(posts).toHaveLength(1)
    expect(h.markSyncedActionItem).toHaveBeenCalledWith(3, 'srv-new', expect.any(Number))
  })

  it('does nothing without a session', async () => {
    h.getUnsyncedActionItems.mockReturnValue([
      { id: 3, description: 'x', completed: false } as unknown as ActionItemRecord
    ])
    const { engine, session } = await freshEngine()
    session.setBackendSession(null)

    await engine.retryUnsynced()

    expect(h.netFetch).not.toHaveBeenCalled()
    expect(h.markSyncedActionItem).not.toHaveBeenCalled()
  })
})

describe('event-driven promotion (Mac TasksStore complete/delete triggers)', () => {
  it('completing a task fires a promote (vacated slot → pull the next staged task up)', async () => {
    const { engine } = await freshEngine()
    engine.toggleTask('b1', true)
    await flush()
    expect(h.promoteIfNeeded).toHaveBeenCalledTimes(1)
  })

  it('un-completing a task does NOT fire a promote (Mac triggers on complete only)', async () => {
    const { engine } = await freshEngine()
    engine.toggleTask('b1', false)
    await flush()
    expect(h.promoteIfNeeded).not.toHaveBeenCalled()
  })

  it('deleting a task fires a promote', async () => {
    h.deleteActionItemByBackendId.mockReturnValue([9])
    const { engine } = await freshEngine()
    engine.deleteTask('b1')
    await flush()
    expect(h.promoteIfNeeded).toHaveBeenCalledTimes(1)
  })

  it('the promote is fire-and-forget — a toggle FAILURE still reverts regardless', async () => {
    // promoteIfNeeded runs alongside the toggle; even if it never resolved, the
    // toggle's own revert-on-PATCH-failure path is independent and must still fire.
    h.promoteIfNeeded.mockReturnValue(new Promise(() => {})) // never settles
    h.netFetch.mockImplementation(async (_u: string, init?: { method?: string }) => {
      if (init?.method === 'PATCH') return h.jsonResponse({}, false, 500)
      return h.jsonResponse({ action_items: [], has_more: false })
    })
    const { engine } = await freshEngine()

    engine.toggleTask('b1', true)
    expect(h.updateCompletionStatus).toHaveBeenCalledWith('b1', true, expect.any(Number))
    await flush()
    // Revert happened despite the never-settling promote.
    expect(h.updateCompletionStatus).toHaveBeenLastCalledWith('b1', false, expect.any(Number))
    expect(h.promoteIfNeeded).toHaveBeenCalledTimes(1)
  })
})

describe('one-time full sync (versioned flag)', () => {
  it('pages everything once when the flag is unset, then persists the flag (sweeps census-capped)', async () => {
    h.appMeta.values = {} // flag unset → full populate due
    h.censusIncomplete = ['b1']
    h.censusCompleted = []
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    expect(h.setAppMeta).toHaveBeenCalledWith('tasksFullSyncCompleted_v3_u1', '1')
    // Both completed=false and completed=true pages were fetched for content…
    const urls = listingCalls().map(urlOf)
    expect(urls.some((u) => u.includes('completed=true'))).toBe(true)
    expect(urls.some((u) => u.includes('completed=false'))).toBe(true)
    expect(urls.every((u) => u.includes('limit=100'))).toBe(true)
    expect(urls.some((u) => u.includes('limit=500'))).toBe(false)
    // …and missing tasks were judged from the (uncapped) census.
    expect(censusCalls()).toHaveLength(2)
  })

  it('full sync keeps listing-capped tail rows (census is the uncapped authority)', async () => {
    // A >2000-doc account: the listing is hard-capped server-side and reports
    // has_more=false, so the listing ids must NEVER decide what is missing.
    h.appMeta.values = {}
    h.censusIncomplete = ['tail1', 'tail2'] // census sees past the cap
    h.censusCompleted = []
    h.serverItems = [] // the (capped) listing delivered nothing
    h.getSyncedActionItemIds.mockReturnValue([
      { backendId: 'tail1', completed: false },
      { backendId: 'tail2', completed: false }
    ])
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    expect(byIdCalls()).toHaveLength(2) // stale content needs a point read even for known IDs
    expect(h.appMeta.values.tasksFullSyncCompleted_v3_u1).not.toBe('1') // both reads failed
    expect(h.deleteActionItemByBackendId).not.toHaveBeenCalled()
  })
})

describe('census diff (the steady-state cut)', () => {
  it('fetches ONLY new and bucket-moved ids — unchanged ids cost zero document reads', async () => {
    h.censusIncomplete = ['a', 'b'] // a is known-incomplete, b is new
    h.censusCompleted = ['c', 'd'] // c is known-completed, d is new
    h.getSyncedActionItemIds.mockReturnValue([
      { backendId: 'a', completed: false },
      { backendId: 'c', completed: true }
    ])
    h.itemsById = {
      b: backendItem({ id: 'b' }),
      d: backendItem({ id: 'd', completed: true })
    }
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    expect(
      byIdCalls()
        .map((c) => urlOf(c))
        .sort()
    ).toEqual(['https://api.example/v1/action-items/b', 'https://api.example/v1/action-items/d'])
    const synced = (h.syncTaskActionItems.mock.calls[0] as unknown[])[0] as {
      backendId: string
    }[]
    expect(synced.map((i) => i.backendId).sort()).toEqual(['b', 'd'])
  })

  it('a remotely toggled id (bucket move) is fetched, flipped, and kept by the UNION keep-set', async () => {
    // b1 was incomplete locally; the backend moved it to completed.
    h.censusIncomplete = []
    h.censusCompleted = ['b1']
    h.getSyncedActionItemIds.mockReturnValue([{ backendId: 'b1', completed: false }])
    h.itemsById = { b1: backendItem({ id: 'b1', completed: true }) }
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    // The authoritative doc landed with the remote bucket…
    const synced = (h.syncTaskActionItems.mock.calls[0] as unknown[])[0] as {
      backendId: string
      completed: boolean
    }[]
    expect(synced).toEqual([expect.objectContaining({ backendId: 'b1', completed: true })])
    // …and the row is in one of the buckets, so it does not count as missing.
    expect(byIdCalls()).toHaveLength(1)
    expect(h.deleteActionItemByBackendId).not.toHaveBeenCalled()
  })

  // Swarm must-fix regression: a mover whose per-id GET failed (or was cut by
  // MAX_CENSUS_LOOKUPS) is PROVEN LIVE by the other bucket's census — the union
  // keep-set must hold it for the next tick instead of letting its old bucket's
  // sweep hard-delete it (which would destroy local-only fields on re-insert).
  it('a bucket-moved row whose per-id GET FAILS is kept (union keep-set), not deleted', async () => {
    h.censusIncomplete = ['x'] // non-empty old bucket — the dangerous case
    h.censusCompleted = ['b1'] // b1 moved here remotely
    h.getSyncedActionItemIds.mockReturnValue([
      { backendId: 'b1', completed: false },
      { backendId: 'x', completed: false }
    ])
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
      const u = String(url)
      if ((init?.method ?? 'GET') === 'GET') {
        if (u.includes('completed=true')) return h.censusResponse(String(url), h.censusCompleted)
        if (u.includes('/v1/action-items/ids'))
          return h.censusResponse(String(url), h.censusIncomplete)
        if (u.endsWith('/b1')) return h.jsonResponse({}, false, 503) // the flip fails
        return h.jsonResponse(backendItem({ id: 'x' }))
      }
      return h.jsonResponse({})
    })
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    // b1 is present in the completed census, so it is not missing.
    expect(byIdCalls()).toHaveLength(1)
    expect(h.deleteActionItemByBackendId).not.toHaveBeenCalled()
  })

  it('a mover cut by MAX_CENSUS_LOOKUPS is kept the same way (no delete past the cap)', async () => {
    // 201 rows all moved buckets remotely; only 200 per-id GETs are allowed.
    const movers = Array.from({ length: 201 }, (_, i) => `m${i}`)
    h.censusIncomplete = []
    h.censusCompleted = movers
    h.getSyncedActionItemIds.mockReturnValue(
      movers.map((id) => ({ backendId: id, completed: false }))
    )
    h.itemsById = Object.fromEntries(movers.map((id) => [id, backendItem({ id, completed: true })]))
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    expect(byIdCalls()).toHaveLength(200) // the cap
    // …and the one un-flipped row survives to the next tick.
    expect(h.deleteActionItemByBackendId).not.toHaveBeenCalled()
  })

  it('a 404 on a census-fetched id is skipped', async () => {
    h.censusIncomplete = ['gone']
    // No itemsById entry → per-id GET 404s.
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    expect(h.syncTaskActionItems).not.toHaveBeenCalled()
  })

  // Swarm should-fix regression: a LOCKED item (backend 402 'paid plan required'
  // on the per-id GET) must not become a per-round zombie that re-bills forever
  // and starves MAX_CENSUS_LOOKUPS — it is negative-cached until its TTL.
  it('a 402 (locked) per-id GET is skipped on subsequent syncs until its TTL', async () => {
    const t0 = 1_700_000_000_000
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(t0)
    let lockedGets = 0
    h.censusIncomplete = ['locked', 'fresh']
    h.getSyncedActionItemIds.mockReturnValue([]) // both ids are new locally
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
      const u = String(url)
      if ((init?.method ?? 'GET') === 'GET') {
        if (u.includes('completed=true')) return h.censusResponse(String(url), [])
        if (u.includes('/v1/action-items/ids'))
          return h.censusResponse(String(url), h.censusIncomplete)
        if (u.endsWith('/locked')) {
          lockedGets++
          return h.jsonResponse({ detail: 'paid plan required' }, false, 402)
        }
        return h.jsonResponse(backendItem({ id: 'fresh' }))
      }
      return h.jsonResponse({})
    })
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()
    expect(lockedGets).toBe(1) // tried once…
    expect(h.syncTaskActionItems).toHaveBeenCalledTimes(1) // …and the fresh id still synced

    nowSpy.mockReturnValue(t0 + 5 * 60_000 + 1) // next window: still inside the TTL
    await engine.scheduleBackgroundSync()
    expect(lockedGets).toBe(1) // not re-billed

    nowSpy.mockReturnValue(t0 + 61 * 60_000) // TTL expired (plan may have changed)
    await engine.scheduleBackgroundSync()
    expect(lockedGets).toBe(2) // retried
  })

  it('one unreadable id does not abort the round — the rest still sync', async () => {
    h.censusIncomplete = ['bad', 'ok']
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
      const u = String(url)
      if ((init?.method ?? 'GET') === 'GET') {
        if (u.includes('completed=true')) return h.censusResponse(String(url), [])
        if (u.includes('/v1/action-items/ids'))
          return h.censusResponse(String(url), h.censusIncomplete)
        if (u.endsWith('/bad')) return h.jsonResponse({}, false, 500)
        return h.jsonResponse(backendItem({ id: 'ok' }))
      }
      return h.jsonResponse({})
    })
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()

    const synced = (h.syncTaskActionItems.mock.calls[0] as unknown[])[0] as {
      backendId: string
    }[]
    expect(synced.map((i) => i.backendId)).toEqual(['ok'])
  })

  it('caps per-sync lookups and converges the remainder on the next window', async () => {
    const ids = Array.from({ length: 201 }, (_, i) => `n${i}`)
    h.censusIncomplete = ids
    h.itemsById = Object.fromEntries(ids.map((id) => [id, backendItem({ id })]))
    const t0 = 1_700_000_000_000
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(t0)
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync()
    expect(byIdCalls()).toHaveLength(200) // MAX_CENSUS_LOOKUPS

    // Storage has now absorbed the first 200 (this test plays storage's role);
    // only the 1 leftover is still "new" for the next window's diff.
    h.getSyncedActionItemIds.mockReturnValue(
      ids.slice(0, 200).map((id) => ({ backendId: id, completed: false }))
    )
    nowSpy.mockReturnValue(t0 + 5 * 60_000 + 1)
    await engine.scheduleBackgroundSync()
    expect(byIdCalls()).toHaveLength(201) // 200 + the 1 leftover picked up
  })
})

describe('failure retry floor + timer', () => {
  it('a sync that got NO backend response (offline) retries after 30s; a served one waits the window', async () => {
    const t0 = 1_700_000_000_000
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(t0)
    let offline = true
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
      const u = String(url)
      if ((init?.method ?? 'GET') === 'GET' && u.includes('/v1/action-items/ids') && offline) {
        throw new TypeError('net offline') // NO response — nothing billed
      }
      if ((init?.method ?? 'GET') === 'GET' && u.includes('/v1/action-items/ids')) {
        return h.censusResponse(String(url), [])
      }
      return h.jsonResponse({ action_items: [], has_more: false })
    })
    const { engine } = await freshEngine()

    await engine.scheduleBackgroundSync() // offline: fails with no response
    nowSpy.mockReturnValue(t0 + 31_000)
    offline = false
    await engine.scheduleBackgroundSync() // within the 5-min window but past the retry floor
    expect(censusCalls()).toHaveLength(3) // 1 offline attempt + the online round's 2

    // Served-response failure: the reads are already billed, so the SAME 30s
    // shortcut must NOT re-buy a round (a partially-failing backend would be
    // re-scanned every 30s).
    let secondCensusFails = false
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
      const u = String(url)
      if ((init?.method ?? 'GET') === 'GET' && u.includes('/v1/action-items/ids')) {
        if (u.includes('completed=true') && secondCensusFails) {
          return h.jsonResponse({}, false, 500) // a RESPONSE — billed
        }
        return h.censusResponse(String(url), [])
      }
      return h.jsonResponse({ action_items: [], has_more: false })
    })
    nowSpy.mockReturnValue(t0 + 331_000) // fresh window (online round stamped at +31s)
    secondCensusFails = true
    await engine.scheduleBackgroundSync() // census #1 served, census #2 500s
    expect(censusCalls()).toHaveLength(5) // 3 + 2 in the failed round
    nowSpy.mockReturnValue(t0 + 363_000) // 30s later — inside the window
    secondCensusFails = false
    await engine.scheduleBackgroundSync()
    expect(censusCalls()).toHaveLength(5) // NO 30s re-buy after a served response
  })

  // Swarm note regression: a sync that fails BECAUSE the session went away (the
  // abort lands in the catch) must not re-stamp the throttle window — sign-out
  // zeroed it via the session reset, and re-stamping would defer the NEXT
  // account's first sync (leaving it reading the previous account's rows).
  it('a sign-out mid-failed sync does not defer the next account’s first sync', async () => {
    h.netFetch.mockImplementation(
      async (url: string, init?: { method?: string; signal?: AbortSignal }) => {
        if ((init?.method ?? 'GET') === 'GET' && String(url).includes('/v1/action-items/ids')) {
          // Hang until the session abort kills the request (like real net.fetch).
          const { promise, reject } = Promise.withResolvers<unknown>()
          init?.signal?.addEventListener('abort', () => reject(new Error('aborted')))
          return promise
        }
        return h.jsonResponse({ action_items: [], has_more: false })
      }
    )
    const { engine, session } = await freshEngine()
    const pending = engine.scheduleBackgroundSync()
    // Sign-out: epoch bump + the app-wired reset (index.ts onSessionReset →
    // resetPendingDeletes) zeroes the throttle stamps.
    session.setBackendSession(null)
    engine.resetPendingDeletes()
    await pending.catch(() => {})

    // The next account signs in and reads: its first sync must run immediately.
    session.setBackendSession(SESSION)
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
      if ((init?.method ?? 'GET') === 'GET' && String(url).includes('/v1/action-items/ids')) {
        return h.censusResponse(String(url), [])
      }
      return h.jsonResponse({ action_items: [], has_more: false })
    })
    await engine.scheduleBackgroundSync()
    expect(censusCalls()).toHaveLength(2) // the new account's round ran NOW
  })

  it('startTaskBackgroundSync ticks a throttled census; a signed-out app stays idle', async () => {
    const fresh = await freshEngine()
    vi.useFakeTimers()
    try {
      fresh.engine.startTaskBackgroundSync()

      // No session → the tick no-ops.
      fresh.session.setBackendSession(null)
      await vi.advanceTimersByTimeAsync(5 * 60_000)
      expect(h.netFetch).not.toHaveBeenCalled()

      fresh.session.setBackendSession(SESSION)
      await vi.advanceTimersByTimeAsync(5 * 60_000)
      expect(censusCalls()).toHaveLength(2) // one round per tick
      await vi.advanceTimersByTimeAsync(5 * 60_000)
      expect(censusCalls()).toHaveLength(4)
    } finally {
      fresh.engine.__stopTaskBackgroundSyncForTest()
      vi.useRealTimers()
    }
  })
})

describe('explicit reconcile (strong path, tasks:reconcile)', () => {
  it('full-lists both buckets, force-reconciles against the census, and restarts the throttle window', async () => {
    const t0 = 1_700_000_000_000
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(t0)
    h.getSyncedActionItemIds.mockReturnValue([{ backendId: 'b1', completed: false }])
    h.censusIncomplete = ['b1']
    const { engine } = await freshEngine()

    await engine.reconcile()

    // The strong path pages both full listings for content…
    expect(listingCalls().length).toBeGreaterThanOrEqual(2)
    expect(
      listingCalls()
        .map(urlOf)
        .every((u) => u.includes('limit=100'))
    ).toBe(true)
    // …and censuses for missing tasks (uncapped, unlike the 2000-doc listing cap).
    expect(censusCalls()).toHaveLength(2)

    // Fresh data just landed: the background window restarts, so an immediate
    // scheduleBackgroundSync is throttled away instead of censusing over it.
    nowSpy.mockReturnValue(t0 + 10_000)
    await engine.scheduleBackgroundSync()
    expect(censusCalls()).toHaveLength(2)
  })

  it('dedupes concurrent reconciles', async () => {
    const { engine } = await freshEngine()
    const a = engine.reconcile()
    const b = engine.reconcile()
    await Promise.all([a, b])
    expect(listingCalls()).toHaveLength(2) // one run's worth (incomplete + completed)
  })

  it('pages at 100 and advances offset by delivered items, not a stale 500 step', async () => {
    h.appMeta.values = {}
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
      const method = init?.method ?? 'GET'
      const u = String(url)
      if (method === 'GET' && u.includes('/v1/action-items/ids')) {
        return h.censusResponse(u, u.includes('completed=true') ? [] : ['i0', 'i1'])
      }
      if (method === 'GET' && u.includes('/v1/action-items?')) {
        if (u.includes('completed=false') && u.includes('offset=0')) {
          expect(u).toContain('limit=100')
          return h.jsonResponse({
            action_items: [backendItem({ id: 'i0' })],
            has_more: true
          })
        }
        if (u.includes('completed=false') && u.includes('offset=1')) {
          return h.jsonResponse({
            action_items: [backendItem({ id: 'i1' })],
            has_more: false
          })
        }
        if (u.includes('completed=false') && u.includes('offset=100')) {
          throw new Error('offset advanced by PAGE_LIMIT instead of delivered length')
        }
        return h.jsonResponse({ action_items: [], has_more: false })
      }
      if (method === 'POST') return h.jsonResponse(backendItem({ id: 'srv-new' }))
      if (method === 'PATCH') return h.jsonResponse(backendItem({ completed: true }))
      if (method === 'DELETE') return h.jsonResponse({}, true, 204)
      return h.jsonResponse({})
    })
    const { engine } = await freshEngine()
    await engine.scheduleBackgroundSync()
    const incompleteOffsets = listingCalls()
      .map(urlOf)
      .filter((u) => u.includes('completed=false'))
    expect(incompleteOffsets.some((u) => u.includes('offset=1'))).toBe(true)
    expect(incompleteOffsets.some((u) => u.includes('offset=100'))).toBe(false)
  })

  it('a listing abort during populate does not retry the same dual-bucket fetch at 30s', async () => {
    h.appMeta.values = {}
    const t0 = 1_700_000_000_000
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(t0)
    h.netFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
      const u = String(url)
      if ((init?.method ?? 'GET') === 'GET' && u.includes('/v1/action-items?')) {
        const err = new Error('aborted')
        err.name = 'AbortError'
        throw err
      }
      if ((init?.method ?? 'GET') === 'GET' && u.includes('/v1/action-items/ids')) {
        return h.censusResponse(String(url), [])
      }
      return h.jsonResponse({ action_items: [], has_more: false })
    })
    const { engine } = await freshEngine()
    await engine.scheduleBackgroundSync()
    const listingsAfterFirst = listingCalls().length
    expect(listingsAfterFirst).toBeGreaterThan(0)
    nowSpy.mockReturnValue(t0 + 31_000)
    await engine.scheduleBackgroundSync()
    expect(listingCalls()).toHaveLength(listingsAfterFirst)
  })
})

// The deterministic cost guard. The script mirrors what the renderer actually
// does over 5 minutes of Tasks use (mount reads; every `tasks:changed` broadcast
// re-reads from the Tasks page, the Hub stats hook, and the Quick Task widget;
// then a toggle, a create, and a rename). Under origin/main EVERY one of these
// reads kicked a paged `GET /v1/action-items?limit=100` hydrate — measured by
// running the identical flushed script against an origin/main worktree:
// 22 listing requests / 500 listing documents / 25 requests total, vs 0 / 0 / 5
// on this branch (see the PR body's before/after request log).
describe('steady-state cost guard (scripted 5-min UI session)', () => {
  it('makes ZERO full-listing requests and ≤2 census requests; only mutations hit the backend', async () => {
    const t0 = 1_700_000_000_000
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(t0)
    h.insertLocalActionItem.mockReturnValue({ id: 99 } as unknown as ActionItemRecord)
    // Populated steady state: 30 incomplete + 10 completed synced rows, census
    // buckets matching exactly (no remote changes during the window).
    const local = [
      ...Array.from({ length: 30 }, (_, i) => ({ backendId: `i${i}`, completed: false })),
      ...Array.from({ length: 10 }, (_, i) => ({ backendId: `c${i}`, completed: true }))
    ]
    h.getSyncedActionItemIds.mockReturnValue(local)
    h.itemsById = { i1: backendItem({ id: 'i1' }) }
    h.censusIncomplete = local.filter((r) => !r.completed).map((r) => r.backendId)
    h.censusCompleted = local.filter((r) => r.completed).map((r) => r.backendId)
    const { engine } = await freshEngine()

    // --- the script (renderer-faithful read/mutation pattern) ---
    // Mount: Tasks page (incomplete + completed), Hub stats (incomplete +
    // completed), Quick Task widget (incomplete).
    engine.listIncomplete()
    engine.listCompleted()
    engine.dashboardSlices()
    await flush()
    // User: view incomplete, switch to completed, open the dashboard.
    engine.listIncomplete()
    engine.listCompleted()
    engine.dashboardSlices()
    await flush()
    // Toggle → broadcast → the three subscribers re-read.
    engine.toggleTask('i0', true)
    await flush()
    for (let i = 0; i < 5; i++) {
      engine.listIncomplete()
      engine.listCompleted()
    }
    // Create → broadcast → re-reads.
    engine.createTask({ description: 'new task' })
    await flush()
    for (let i = 0; i < 5; i++) {
      engine.listIncomplete()
      engine.listCompleted()
    }
    // Rename → broadcast → re-reads.
    engine.updateTask('i1', { description: 'renamed' })
    await flush()
    for (let i = 0; i < 5; i++) {
      engine.listIncomplete()
      engine.listCompleted()
    }
    // The window ends just before the timer's second tick.
    nowSpy.mockReturnValue(t0 + 5 * 60_000 - 1)
    engine.listIncomplete()
    await flush()
    // --- end of script ---

    // The cut: zero full listings in the whole window…
    expect(listingCalls()).toHaveLength(0)
    // …exactly one census round (2 requests, one per bucket)…
    expect(censusCalls()).toHaveLength(2)
    // …no per-id document fetch by the sync (the census matched the local store), just the
    // one the rename makes to see what the server holds…
    expect(byIdCalls().map(urlOf)).toEqual(['https://api.example/v1/action-items/i1'])
    // …and the only other backend traffic is the three mutation writes
    // (toggle PATCH + create POST + rename PATCH), which are user-caused.
    const methods = h.netFetch.mock.calls.map((c) => c[1]?.method ?? 'GET')
    expect(methods.filter((m) => m === 'GET')).toHaveLength(3) // the census + the rename
    expect(methods.filter((m) => m === 'PATCH')).toHaveLength(2) // toggle + rename
    expect(methods.filter((m) => m === 'POST')).toHaveLength(1) // create

    // The reads stayed instant and local throughout.
    expect(h.getLocalActionItems).toHaveBeenCalled()
  })
})
