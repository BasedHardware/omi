// Task edits the server did not take, run against the REAL task store (node:sqlite) and a
// small fake server that can be down, lose its answer, or refuse.
import { DatabaseSync } from 'node:sqlite'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as store from '../ipc/taskStore'
import type { TaskStoreDb } from '../ipc/taskStore'

const h = vi.hoisted(() => ({
  db: null as unknown,
  meta: {} as Record<string, string>,
  netFetch: vi.fn(),
  send: vi.fn()
}))

vi.mock('electron', () => ({
  net: { fetch: h.netFetch },
  BrowserWindow: {
    getAllWindows: () => [{ isDestroyed: () => false, webContents: { send: h.send } }]
  }
}))
vi.mock('../assistants/tasks/create', () => ({ promoteIfNeeded: async () => {} }))
vi.mock('../observability/backendDegraded', () => ({
  isBackendDegraded: () => false,
  noteBackendStatus: () => {}
}))
// The same thin wrappers as db.ts: every storage function bound to the open database.
vi.mock('../ipc/db', async () => {
  const real = (await vi.importActual('../ipc/taskStore')) as Record<string, unknown>
  const bound = Object.entries(real)
    .filter(([name]) => name.endsWith('On'))
    .map(([name, fn]) => [
      name.slice(0, -2),
      (...args: unknown[]) => (fn as (...a: unknown[]) => unknown)(h.db, ...args)
    ])
  return {
    ...Object.fromEntries(bound),
    getUnsyncedActionItems: () => store.getUnsyncedActionItemsOn(db(), { now: Date.now() }),
    getAppMeta: (key: string) => h.meta[key] ?? null,
    setAppMeta: (key: string, value: string) => void (h.meta[key] = value)
  }
})

const A = 'buy oat milk'
const B = 'buy soy milk'
const C = 'buy rice milk'
const DUE = 1_900_000_000_000

type Json = Record<string, unknown>
type Mode = 'up' | 'offline' | 'loses the answer' | number
let remote: Json | null
let mode: Mode
let clock: number
let requests: { method: string; body?: Json }[]

const sessionFor = (uid: string): never =>
  ({
    apiBase: 'https://api.example',
    desktopApiBase: 'https://desktop.example',
    token: `x.${Buffer.from(JSON.stringify({ user_id: uid })).toString('base64')}.y`
  }) as never
const db = (): TaskStoreDb => h.db as TaskStoreDb
const local = (): { description: string; dueAt: number | null } | undefined =>
  store.getLocalActionItemsOn(db())[0]
const waiting = (): unknown[] => store.getPendingEditsOn(db(), 'u1').map((e) => e.value)
const writes = (): unknown[] => requests.filter((r) => r.method === 'PATCH').map((r) => r.body)
const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0))
/** A change on the server, by this app or by the phone; the server stamps it. */
const change = (fields: Json): void => {
  remote = { ...remote, ...fields, updated_at: new Date((clock += 1000)).toISOString() }
}

async function start(uid: string | null = 'u1') {
  vi.resetModules()
  const session = await import('../assistants/core/session')
  const engine = await import('./taskSyncEngine')
  if (uid) session.setBackendSession(sessionFor(uid))
  return { engine, session }
}

beforeEach(() => {
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  h.send.mockClear()
  h.db = new DatabaseSync(':memory:')
  db().exec(store.TASK_TABLES_SCHEMA)
  h.meta = { tasksFullSyncCompleted_v3_u1: '1', tasksFullSyncCompleted_v3_u2: '1' }
  h.meta.tasksOwnerUid = 'u1'
  clock = Date.parse('2026-01-01T00:00:00Z')
  remote = { id: 'b1', completed: false, created_at: new Date(clock).toISOString() }
  change({ description: A, due_at: null })
  store.syncTaskActionItemsOn(
    db(),
    [
      {
        backendId: 'b1',
        description: A,
        completed: false,
        dueAt: null,
        createdAt: clock,
        updatedAt: clock
      }
    ],
    { now: clock }
  )
  mode = 'up'
  requests = []
  h.netFetch.mockReset()
  h.netFetch.mockImplementation(async (url: string, init: { method: string; body?: string }) => {
    const answer = (status: number, data: unknown = {}): unknown => ({
      ok: status < 300,
      headers: new Headers(),
      status,
      json: async () => data
    })
    const isTask = String(url).endsWith('/v1/action-items/b1')
    if (!isTask) {
      if (mode === 'offline') throw new TypeError('offline')
      if (init.method === 'POST' && typeof mode === 'number') return answer(mode)
      if (String(url).includes('/ids'))
        return answer(200, {
          ids: remote && url.endsWith('false') ? ['b1'] : [],
          completed_scope: url.endsWith('true')
        })
      const rows = remote && url.includes('completed=false') ? [remote] : []
      return answer(200, { action_items: rows, has_more: false })
    }
    const body = init.body ? (JSON.parse(init.body) as Json) : undefined
    requests.push({ method: init.method, body })
    if (mode === 'offline') throw new TypeError('offline')
    if (typeof mode === 'number') return answer(mode)
    if (!remote) return answer(404)
    if (init.method === 'DELETE') {
      remote = null
      return answer(204)
    }
    if (init.method === 'PATCH') {
      change(body!)
      if (mode === 'loses the answer') throw new TypeError('connection lost')
    }
    return answer(200, remote)
  })
})

it('repairs a v2 install once without losing an unsent edit or an unsent new task', async () => {
  h.meta = { tasksOwnerUid: 'u1', tasksFullSyncCompleted_v2_u1: '1' }
  const { engine } = await start()
  const draft = store.insertLocalActionItemOn(db(), {
    description: C,
    createdAt: clock,
    updatedAt: clock
  })
  mode = 503 // single-item reads and writes fail, listings still work
  engine.updateTask('b1', { description: B })
  await flush()
  change({ due_at: new Date(DUE).toISOString() })
  remote!.updated_at = new Date(Date.now() + 60_000).toISOString()
  await engine.scheduleBackgroundSync()
  expect(store.getLocalActionItemsOn(db()).find((row) => row.backendId === 'b1')).toMatchObject({
    description: B,
    dueAt: DUE
  })
  expect(store.getUnsyncedActionItemsOn(db(), { now: Date.now() })).toEqual([draft])
  expect(h.netFetch.mock.calls.some(([, init]) => init.method === 'POST')).toBe(true)
  expect(waiting()).toEqual([B])
  expect(h.meta.tasksFullSyncCompleted_v3_u1).toBe('1')
  const listings = () =>
    h.netFetch.mock.calls.filter(([url]) => String(url).includes('/v1/action-items?'))
  expect(listings()).toHaveLength(2)
  engine.resetPendingDeletes()
  await engine.scheduleBackgroundSync()
  expect(listings()).toHaveLength(2)
})

describe('an edit whose answer was lost', () => {
  it('never writes over a value another device set back', async () => {
    const { engine } = await start()
    mode = 'loses the answer'
    engine.updateTask('b1', { description: B })
    await flush()
    expect(remote!.description).toBe(B) // it did arrive
    mode = 'offline'
    engine.updateTask('b1', { description: C })
    await flush()

    mode = 'up'
    change({ description: A }) // the phone sets it back to what this PC first showed
    await engine.scheduleBackgroundSync()

    expect(remote!.description).toBe(A)
    expect(local()!.description).toBe(A)
    expect(writes()).toEqual([{ description: B }])
    expect(waiting()).toEqual([])
    expect(h.send).toHaveBeenCalledWith(
      'tasks:opFailed',
      expect.objectContaining({ op: 'update', message: expect.stringContaining('another device') })
    )
  })

  it('sends the later text when nobody else changed the task', async () => {
    const { engine } = await start()
    mode = 'loses the answer'
    engine.updateTask('b1', { description: B })
    await flush()
    mode = 'offline'
    engine.updateTask('b1', { description: C })
    await flush()
    mode = 'up'
    await engine.scheduleBackgroundSync()
    expect(remote!.description).toBe(C)
    expect(waiting()).toEqual([])
  })

  it('is sent again when it never arrived, also after a restart', async () => {
    const first = await start()
    const route = h.netFetch.getMockImplementation()!
    h.netFetch.mockImplementation(async (url: string, init: { method: string }) => {
      if (init.method === 'PATCH') throw new TypeError('timed out')
      return route(url, init)
    })
    first.engine.updateTask('b1', { description: B })
    await flush()
    expect(remote!.description).toBe(A)

    h.netFetch.mockImplementation(route)
    const { engine } = await start()
    await engine.scheduleBackgroundSync()
    expect(remote!.description).toBe(B)
    const sent = writes().length
    await (await start()).engine.scheduleBackgroundSync()
    expect(writes()).toHaveLength(sent) // delivered once
  })

  it('is not sent again when the server already has it', async () => {
    const { engine } = await start()
    mode = 'loses the answer'
    engine.updateTask('b1', { description: B })
    await flush()
    mode = 'up'
    await engine.scheduleBackgroundSync()
    expect(writes()).toHaveLength(1)
    expect(waiting()).toEqual([])
  })

  it('is settled before a tick of the same task moves updated_at', async () => {
    const { engine } = await start()
    h.netFetch.mockImplementationOnce(h.netFetch.getMockImplementation()!)
    h.netFetch.mockImplementationOnce(async () => {
      throw new TypeError('timed out')
    })
    engine.updateTask('b1', { description: B })
    await flush()
    expect(remote!.description).toBe(A)
    engine.toggleTask('b1', true)
    await flush()
    expect(remote).toMatchObject({ description: B, completed: true })
  })
})

describe('an edit made while the server could not be reached', () => {
  it('leaves a field another device changed, and still sends the other one', async () => {
    const { engine } = await start()
    mode = 'offline'
    engine.updateTask('b1', { description: B, dueAt: DUE })
    await flush()
    mode = 'up'
    change({ description: 'phone' })
    await engine.scheduleBackgroundSync()
    expect(writes()).toEqual([{ due_at: new Date(DUE).toISOString() }])
    expect(remote!.description).toBe('phone')
    expect(local()).toMatchObject({ description: 'phone', dueAt: DUE })
  })

  it('is not hidden by a full refresh that shows the older server text', async () => {
    const { engine } = await start()
    mode = 402
    engine.updateTask('b1', { description: B })
    await flush()
    db().prepare('UPDATE action_items SET updated_at = 0').run() // past the 60s shield
    await engine.reconcile()
    expect(local()!.description).toBe(B)
    expect(waiting()).toEqual([B])
  })

  it('costs one request per pass however many tasks wait', async () => {
    const { engine } = await start()
    for (const id of ['b2', 'b3', 'b4']) {
      store.syncTaskActionItemsOn(
        db(),
        [{ backendId: id, description: id, completed: false, createdAt: 1, updatedAt: 1 }],
        { now: 1 }
      )
      store.savePendingEditsOn(db(), 'u1', id, { description: `${id} edited` })
    }
    h.netFetch.mockClear()
    h.netFetch.mockImplementation(async () => ({ ok: false, status: 503, json: async () => ({}) }))
    await engine.scheduleBackgroundSync()
    expect(h.netFetch.mock.calls.filter((c) => /\/b\d$/.test(c[0]))).toHaveLength(1)
  })
})

describe('an edit made now', () => {
  it('does not write over a newer server value this PC had not seen', async () => {
    const { engine } = await start()
    change({ description: 'phone, yesterday' })
    engine.updateTask('b1', { description: B, dueAt: DUE })
    await flush()
    expect(writes()).toEqual([{ due_at: new Date(DUE).toISOString() }])
    expect(remote!.description).toBe('phone, yesterday')
    expect(local()).toMatchObject({ description: 'phone, yesterday', dueAt: DUE })
    expect(waiting()).toEqual([])
    expect(h.send).toHaveBeenCalledWith(
      'tasks:opFailed',
      expect.objectContaining({ op: 'update', message: expect.stringContaining('another device') })
    )
  })

  it('and changed again while it is on its way arrives as last typed', async () => {
    const { engine } = await start()
    engine.updateTask('b1', { description: B })
    engine.updateTask('b1', { description: C })
    await flush()
    engine.updateTask('b1', { description: A })
    await flush()
    expect(remote!.description).toBe(A)
    expect(h.send).not.toHaveBeenCalledWith('tasks:opFailed', expect.anything())
  })

  it('that the server refuses for good goes back to the server text, and says so', async () => {
    const route = h.netFetch.getMockImplementation()!
    h.netFetch.mockImplementation(async (url: string, init: { method: string }) =>
      init.method === 'PATCH'
        ? { ok: false, status: 422, json: async () => ({}) }
        : route(url, init)
    )
    const { engine } = await start()
    engine.updateTask('b1', { description: B })
    await flush()
    expect(local()!.description).toBe(A)
    expect(waiting()).toEqual([])
    expect(h.send).toHaveBeenCalledWith('tasks:opFailed', expect.objectContaining({ op: 'update' }))
  })
})

describe('an edit that cannot be sent yet', () => {
  it('made while signed out goes out when the same account signs in', async () => {
    const { engine, session } = await start(null)
    engine.updateTask('b1', { description: B })
    await flush()
    expect(requests).toEqual([])
    session.setBackendSession(sessionFor('u1'))
    await engine.scheduleBackgroundSync()
    expect(remote!.description).toBe(B)
  })

  it('survives an expired session', async () => {
    const { engine, session } = await start()
    mode = 'offline'
    engine.updateTask('b1', { description: B })
    await flush()
    session.onSessionReset(engine.resetPendingDeletes)
    session.setBackendSession(null)
    mode = 'up'
    session.setBackendSession(sessionFor('u1'))
    await engine.scheduleBackgroundSync()
    expect(remote!.description).toBe(B)
  })

  it('never goes out under another account', async () => {
    const { engine, session } = await start(null)
    engine.updateTask('b1', { description: B })
    session.setBackendSession(sessionFor('u2'))
    await engine.scheduleBackgroundSync()
    await engine.reconcile()
    expect(writes()).toEqual([])
    expect(remote!.description).toBe(A)
  })

  it('waits out a 402 and is sent once the task can be written', async () => {
    const { engine } = await start()
    mode = 402
    engine.updateTask('b1', { description: B })
    await flush()
    expect(waiting()).toEqual([B])
    mode = 'up'
    await engine.reconcile()
    expect(remote!.description).toBe(B)
    expect(waiting()).toEqual([])
  })
})

describe('an edit of a task that is then deleted', () => {
  it('is cancelled with the task and never sent', async () => {
    const { engine } = await start()
    mode = 'offline'
    engine.updateTask('b1', { description: B })
    await flush()
    engine.deleteTask('b1')
    expect(waiting()).toEqual([])
    await flush()
    mode = 'up'
    await engine.scheduleBackgroundSync()
    expect(writes()).toEqual([])
  })

  it.each(['GET', 'PATCH'])('is dropped when the delete comes during its %s', async (method) => {
    const { engine } = await start()
    const route = h.netFetch.getMockImplementation()!
    let release = (): void => {}
    const held = new Promise<void>((resolve) => (release = resolve))
    h.netFetch.mockImplementation(async (url: string, init: { method: string }) => {
      const answer = await route(url, init)
      if (init.method === method) await held
      return answer
    })
    engine.updateTask('b1', { description: B })
    await flush()
    engine.deleteTask('b1')
    await flush()
    release()
    await flush()
    expect(writes()).toHaveLength(method === 'PATCH' ? 1 : 0)
    expect(local()).toBeUndefined() // the late answer does not bring the task back
  })

  it.each([
    ['a refused edit', 404],
    ['a refused edit', 422],
    ['a saved edit', 200],
    ['a late tick', 200]
  ])('stays deleted after %s (%i), also once the delete is confirmed', async (what, status) => {
    const { engine } = await start()
    const route = h.netFetch.getMockImplementation()!
    const before = { ...remote }
    let release = (): void => {}
    const held = new Promise<void>((resolve) => (release = resolve))
    h.netFetch.mockImplementation(async (url: string, init: { method: string }) => {
      if (init.method !== 'PATCH') return route(url, init)
      await held
      return { ok: status < 300, status, json: async () => before }
    })
    if (what === 'a late tick') engine.toggleTask('b1', true)
    else engine.updateTask('b1', { description: B })
    await flush()
    engine.deleteTask('b1')
    await flush()
    expect(engine.__isTombstonedForTest('b1')).toBe(false) // confirmed: no guard is left
    release()
    await flush()
    expect(local()).toBeUndefined()
    expect(h.send).not.toHaveBeenCalledWith('tasks:opFailed', expect.anything())
  })

  it('does not store the old answer when another device deleted it before the write', async () => {
    const { engine } = await start()
    const route = h.netFetch.getMockImplementation()!
    h.netFetch.mockImplementation(async (url: string, init: { method: string }) => {
      if (init.method === 'PATCH') remote = null
      return route(url, init)
    })
    engine.updateTask('b1', { description: B })
    await flush()
    expect(local()!.description).toBe(B) // untouched until the next census removes the row
    expect(waiting()).toEqual([])
    expect(h.send).not.toHaveBeenCalledWith('tasks:opFailed', expect.anything())
  })

  it('is forgotten when another device deleted the task', async () => {
    const { engine } = await start()
    mode = 'offline'
    engine.updateTask('b1', { description: B })
    await flush()
    mode = 'up'
    remote = null
    await engine.scheduleBackgroundSync()
    expect(writes()).toEqual([])
    expect(waiting()).toEqual([])
  })
})
