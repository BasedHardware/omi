// Changes the backend has not confirmed: edits, ticks and deletes made offline or with
// no session must be sent later and must not be undone by an older server copy. Runs
// the real engine on the real store (node:sqlite) against a small pretend server.
import { DatabaseSync } from 'node:sqlite'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { TaskStoreDb } from '../ipc/taskStore'

type ServerTask = {
  id: string
  description: string
  completed: boolean
  due_at: string | null
  created_at: string
  updated_at: string
}
type Init = { method?: string; body?: string; headers?: Record<string, string> }

const h = vi.hoisted(() => ({
  db: null as unknown,
  fetch: vi.fn(),
  send: vi.fn(),
  // Same store as the wrappers in ipc/db, which can't load under plain node.
  meta: {} as Record<string, string>
}))

vi.mock('electron', () => ({
  net: { fetch: h.fetch },
  BrowserWindow: {
    getAllWindows: () => [{ isDestroyed: () => false, webContents: { send: h.send } }]
  }
}))
vi.mock('../assistants/tasks/create', () => ({ promoteIfNeeded: vi.fn(async () => {}) }))
vi.mock('../observability/backendDegraded', () => ({
  isBackendDegraded: () => false,
  noteBackendStatus: vi.fn()
}))
vi.mock('../ipc/db', async () => {
  const store = await vi.importActual<Record<string, unknown>>('../ipc/taskStore')
  const bound: Record<string, unknown> = {
    getAppMeta: (k: string) => h.meta[k] ?? null,
    setAppMeta: (k: string, v: string) => void (h.meta[k] = v),
    getUnsyncedActionItems: () =>
      (store.getUnsyncedActionItemsOn as (...a: unknown[]) => unknown)(h.db, { now: Date.now() })
  }
  for (const [name, fn] of Object.entries(store)) {
    const wrapper = name.replace(/On$/, '')
    if (name.endsWith('On') && !(wrapper in bound)) {
      bound[wrapper] = (...args: unknown[]) => (fn as (...a: unknown[]) => unknown)(h.db, ...args)
    }
  }
  return bound
})

const TOKEN = `x.${Buffer.from(JSON.stringify({ user_id: 'u1' })).toString('base64')}.y`
const SESSION = { apiBase: 'https://api', desktopApiBase: 'https://desktop', token: TOKEN }

let server: Map<string, ServerTask>
let network: 'up' | 'down' | number
let mutations: string[]
let createdByKey: Map<string, string>

function serve(url: string, init: Init = {}): unknown {
  const method = init.method ?? 'GET'
  const reply = (data: unknown, status = 200): unknown => ({
    ok: status < 400,
    status,
    json: async () => data
  })
  if (method !== 'GET') mutations.push(`${method} ${url.replace('https://api/v1', '')}`)
  if (network === 'down') throw new TypeError('net::ERR_INTERNET_DISCONNECTED')
  if (typeof network === 'number') return reply({}, network)
  const path = new URL(url)
  if (path.pathname.endsWith('/ids')) {
    const completed = path.searchParams.get('completed') === 'true'
    return reply({
      ids: [...server.values()].filter((t) => t.completed === completed).map((t) => t.id)
    })
  }
  const id = path.pathname.match(/action-items\/(.+)$/)?.[1]
  if (method === 'POST') {
    // Like the backend: only a repeated Idempotency-Key is recognised as a repeat.
    const key = init.headers?.['Idempotency-Key']
    const id = (key && createdByKey.get(key)) || `new${server.size}`
    if (key) createdByKey.set(key, id)
    const now = new Date(Date.now()).toISOString()
    const body = JSON.parse(init.body!) as Pick<ServerTask, 'description' | 'completed'>
    if (!server.has(id))
      server.set(id, { due_at: null, ...body, id, created_at: now, updated_at: now })
    return reply({ ...server.get(id) })
  }
  if (!id) {
    const completed = path.searchParams.get('completed') === 'true'
    return reply({
      action_items: [...server.values()].filter((t) => t.completed === completed),
      has_more: false
    })
  }
  const task = server.get(id)
  if (!task) return reply({}, 404)
  if (method === 'DELETE') server.delete(id)
  if (method === 'PATCH') {
    Object.assign(task, JSON.parse(init.body!), { updated_at: new Date(Date.now()).toISOString() })
  }
  return reply({ ...task })
}

async function start(): Promise<{
  engine: typeof import('./taskSyncEngine')
  session: typeof import('../assistants/core/session')
}> {
  vi.resetModules() // a fresh process: nothing in memory survives, the database does
  const session = await import('../assistants/core/session')
  const engine = await import('./taskSyncEngine')
  session.setBackendSession(SESSION)
  return { engine, session }
}

const settle = (): Promise<unknown> => vi.advanceTimersByTimeAsync(1_000)
const local = async (): Promise<
  { description: string; completed: boolean; dueAt: number | null }[]
> =>
  (await import('../ipc/taskStore'))
    .getLocalActionItemsOn(h.db as TaskStoreDb)
    .map(({ description, completed, dueAt }) => ({ description, completed, dueAt }))

beforeEach(async () => {
  vi.useFakeTimers({ now: Date.parse('2026-06-01T12:00:00Z') })
  const { TASK_TABLES_SCHEMA } = await import('../ipc/taskStore')
  const db = new DatabaseSync(':memory:')
  db.exec(TASK_TABLES_SCHEMA)
  h.db = db
  h.meta = {}
  h.send.mockClear()
  network = 'up'
  mutations = []
  createdByKey = new Map()
  const at = '2026-05-01T00:00:00Z'
  server = new Map(
    ['b1', 'b2'].map((id) => [
      id,
      {
        id,
        description: `task ${id}`,
        completed: false,
        due_at: null,
        created_at: at,
        updated_at: at
      }
    ])
  )
  h.fetch.mockImplementation(async (url: string, init?: Init) => serve(url, init))
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  const { engine } = await start()
  await engine.scheduleBackgroundSync() // first sync: both tasks are here
  expect(await local()).toHaveLength(2)
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

const FIVE_MIN = 5 * 60_000 + 1

describe('an edit the backend did not get', () => {
  it('is sent by a later sync, even after a restart, and Refresh does not undo it', async () => {
    const due = Date.parse('2026-06-09T09:00:00Z')
    const first = await start()
    network = 'down'
    first.engine.updateTask('b1', { description: 'edited offline', dueAt: due })
    await settle()

    network = 'up'
    const { engine } = await start()
    await vi.advanceTimersByTimeAsync(FIVE_MIN)
    await engine.reconcile()

    expect(server.get('b1')).toMatchObject({
      description: 'edited offline',
      due_at: '2026-06-09T09:00:00.000Z',
      completed: false
    })
    expect(await local()).toContainEqual({
      description: 'edited offline',
      completed: false,
      dueAt: due
    })
    // Sent once, then settled.
    mutations = []
    await vi.advanceTimersByTimeAsync(FIVE_MIN)
    await engine.reconcile()
    expect(mutations).toEqual([])
  })

  it('keeps the edit while sending fails, and still takes the other fields from the server', async () => {
    const { engine } = await start()
    network = 503
    engine.updateTask('b1', { description: 'mine' })
    await settle()
    await vi.advanceTimersByTimeAsync(FIVE_MIN)
    // Only writes fail now; meanwhile the phone set a due date and its own title.
    Object.assign(server.get('b1')!, { description: 'theirs', due_at: '2026-06-05T00:00:00Z' })
    network = 'up'
    h.fetch.mockImplementation(async (url: string, init?: Init) =>
      init?.method === 'PATCH' ? { ok: false, status: 503 } : serve(url, init)
    )
    await engine.reconcile()
    expect(await local()).toContainEqual({
      description: 'mine',
      completed: false,
      dueAt: Date.parse('2026-06-05T00:00:00Z')
    })
  })

  it('a newer edit made while the first is still being sent is not lost', async () => {
    const { engine } = await start()
    let answer = (): void => {}
    h.fetch.mockImplementationOnce(async (url: string, init?: Init) => {
      const res = serve(url, init)
      await new Promise<void>((r) => (answer = r))
      return res
    })
    engine.updateTask('b1', { description: 'first' })
    await settle()
    network = 'down'
    engine.updateTask('b1', { description: 'second' })
    await settle()
    answer()
    network = 'up'
    await vi.advanceTimersByTimeAsync(FIVE_MIN)
    await engine.reconcile()
    expect(server.get('b1')!.description).toBe('second')
  })

  it('gives up on an edit the backend refuses instead of asking forever', async () => {
    const { engine } = await start()
    network = 422
    engine.updateTask('b1', { description: 'refused' })
    await settle()
    network = 'up'
    mutations = []
    await vi.advanceTimersByTimeAsync(FIVE_MIN)
    await engine.reconcile()
    expect(mutations).toEqual([])
    expect((await local()).map((t) => t.description)).toContain('task b1')
  })
})

describe('a tick made with no session', () => {
  it('stays ticked and is sent once a session arrives', async () => {
    const { engine, session } = await start()
    session.setBackendSession(null)
    engine.toggleTask('b1', true)
    await settle()
    session.setBackendSession(SESSION)
    await vi.advanceTimersByTimeAsync(FIVE_MIN)
    await engine.scheduleBackgroundSync()

    expect(server.get('b1')!.completed).toBe(true)
    expect(await local()).toContainEqual({ description: 'task b1', completed: true, dueAt: null })
  })
})

describe('a delete the backend did not get', () => {
  it.each(['offline', 'no session'])(
    'is sent later and the task never comes back (%s)',
    async (why) => {
      const { engine, session } = await start()
      if (why === 'offline') network = 'down'
      else session.setBackendSession(null)
      engine.deleteTask('b1')
      await settle()

      network = 'up'
      const next = await start() // the app was closed in between
      await vi.advanceTimersByTimeAsync(20 * 60_000)
      await next.engine.scheduleBackgroundSync()
      await vi.advanceTimersByTimeAsync(FIVE_MIN)
      await next.engine.reconcile()

      expect([...server.keys()]).toEqual(['b2'])
      expect((await local()).map((t) => t.description)).toEqual(['task b2'])
      expect(h.send).not.toHaveBeenCalledWith('tasks:opFailed', expect.anything())
    }
  )

  it('keeps the task hidden for as long as the delete cannot be sent', async () => {
    const { engine } = await start()
    h.fetch.mockImplementation(async (url: string, init?: Init) =>
      init?.method === 'DELETE' ? { ok: false, status: 503 } : serve(url, init)
    )
    engine.deleteTask('b1')
    await settle()
    for (let i = 0; i < 4; i++) {
      await vi.advanceTimersByTimeAsync(FIVE_MIN)
      await engine.reconcile()
      expect((await local()).map((t) => t.description)).toEqual(['task b2'])
    }
  })
})

describe('a create whose reply was lost', () => {
  it('is not made twice, and two tasks with the same title stay two', async () => {
    const { engine } = await start()
    h.fetch.mockImplementationOnce(async (url: string, init?: Init) => {
      serve(url, init) // saved…
      throw new TypeError('net::ERR_CONNECTION_RESET') // …but the app never hears
    })
    engine.createTask({ description: 'buy milk' })
    engine.createTask({ description: 'buy milk' })
    await settle()
    const next = await start()
    await vi.advanceTimersByTimeAsync(FIVE_MIN)
    await next.engine.reconcile()

    const milk = (t: { description: string }): boolean => t.description === 'buy milk'
    expect([...server.values()].filter(milk)).toHaveLength(2)
    expect((await local()).filter(milk)).toHaveLength(2)
  })
})
