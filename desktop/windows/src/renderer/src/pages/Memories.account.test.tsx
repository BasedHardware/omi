// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { Memory } from '../hooks/useMemories'
import { cache, publish, resetMemoriesCache } from '../lib/memoriesCache'

// Both accounts hold the same text, so the same ids. Whatever A clicked must never reach B.
// The page stays mounted here, as it does while the app is still switching accounts.
type Config = { __canSend?: () => boolean; params?: { offset?: number } }
type User = { uid: string } | null
const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  listeners: new Set<(user: { uid: string } | null) => void>(),
  sent: [] as string[],
  onGet: (): void => {},
  toast: vi.fn()
}))
vi.mock('../lib/firebase', () => ({
  auth: h.auth,
  onAuthStateChanged: (_auth: unknown, fn: (user: User) => void) => {
    h.listeners.add(fn)
    return () => h.listeners.delete(fn)
  }
}))
vi.mock('../lib/toast', () => ({ toast: h.toast }))
vi.mock('../hooks/useMemoryGraph', () => ({
  useMemoryGraph: () => ({ graph: { nodes: [], edges: [] }, rebuild: vi.fn(), rebuilding: false })
}))
vi.mock('../lib/apiClient', () => {
  // Like the real client: asks first, then sends as whoever is signed in.
  const send = (method: string, path: string, config?: Config): void => {
    if (config?.__canSend && !config.__canSend())
      throw Object.assign(new Error('Request owner changed'), { notSent: true })
    h.sent.push(`${h.auth.currentUser?.uid} ${method} ${path}`)
  }
  return {
    omiApi: {
      get: async (path: string, config?: Config) => {
        send('GET', path, config)
        const who = h.auth.currentUser?.uid
        h.onGet()
        return { data: config?.params?.offset ? [] : [mem('a', who), mem('b', who)] }
      },
      delete: async (path: string, config?: Config) => send('DELETE', path, config)
    }
  }
})

import { Memories } from './Memories'

function mem(id: string, uid = 'A'): Record<string, string> {
  const at = '2026-01-01T00:00:00Z'
  return { id, uid, content: `Memory ${id}`, created_at: at, updated_at: at }
}
const deletes = (): string[] => h.sent.filter((s) => s.includes('DELETE'))
const tick = (ms: number): Promise<void> =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
/** `ready`: the app has finished switching this device to the account. */
async function signIn(uid: string | null, ready = false): Promise<void> {
  h.auth.currentUser = uid ? { uid } : null
  if (uid && ready) localStorage.setItem('omi.lastSignedInUid', uid)
  await act(async () => h.listeners.forEach((fn) => fn(h.auth.currentUser)))
}
async function clickDelete(id: string): Promise<void> {
  fireEvent.click(screen.getByText(`Memory ${id}`))
  fireEvent.click(screen.getByLabelText('Delete memory'))
  await tick(0)
}
async function selectAll(): Promise<void> {
  fireEvent.click(screen.getByText('Select'))
  await tick(0)
  fireEvent.click(screen.getByText('Select all (2)'))
}

describe('Memories — what one account chose is never sent for another', () => {
  beforeEach(async () => {
    vi.useFakeTimers()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    localStorage.clear()
    h.sent.length = 0
    h.onGet = () => {}
    h.toast.mockClear()
    resetMemoriesCache()
    await signIn('A', true)
    cache.list = [mem('a'), mem('b')] as unknown as Memory[]
    cache.loaded = true
    render(
      <MemoryRouter>
        <Memories />
      </MemoryRouter>
    )
  })
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('sends a single delete after the Undo time for the account that clicked', async () => {
    await clickDelete('a')
    await tick(4900)
    expect(deletes()).toEqual([])
    await tick(300)
    expect(deletes()).toEqual(['A DELETE /v3/memories/a'])
  })

  it.each([
    ['another account signs in', ['B']],
    ['the person signs out', [null]],
    ['the person signs out and in again', [null, 'A']],
    ['another account was in between', ['B', 'A']]
  ])('drops a single delete that waits for Undo when %s', async (_name, users) => {
    await clickDelete('a')
    await tick(4000)
    for (const uid of users) await signIn(uid, true)
    expect(screen.queryByText('Undo')).toBeNull()
    await tick(6000)
    expect(deletes()).toEqual([])
  })

  it.each(['timeout', 'dismissal', 'replacement'])(
    'sends nothing on %s when the other sign-in is not announced yet',
    async (how) => {
      await clickDelete('a')
      h.auth.currentUser = { uid: 'B' }
      localStorage.setItem('omi.lastSignedInUid', 'B')
      if (how === 'dismissal') fireEvent.click(screen.getByLabelText('Dismiss and delete now'))
      if (how === 'replacement') await clickDelete('b')
      await tick(how === 'replacement' ? 1000 : 6000)
      expect(deletes()).toEqual([])
    }
  )

  it.each([null, 'B'])('takes no delete while %s is not ready on this device', async (uid) => {
    h.auth.currentUser = uid ? { uid } : null
    await clickDelete('a')
    expect(screen.queryByText('Undo')).toBeNull()
    expect(screen.getByText('Memory a')).toBeTruthy()
    fireEvent.click(screen.getByText('Select'))
    await tick(6000)
    expect(h.sent).toEqual([])
    expect(h.toast.mock.calls.map((c) => c[0])).toEqual([
      'Could not delete memory',
      'Could not load all memories'
    ])
  })

  it('lets the next account delete the memory with the same id', async () => {
    await clickDelete('a')
    await tick(5200)
    await signIn('B', true)
    act(() => publish([mem('a', 'B'), mem('b', 'B')] as unknown as Memory[]))
    await clickDelete('a')
    await tick(5200)
    expect(deletes()).toEqual(['A DELETE /v3/memories/a', 'B DELETE /v3/memories/a'])
  })

  it.each([
    ['A signs out and in again', [null, 'A']],
    ['B was in between', ['B', 'A']],
    ['B signs in', ['B']]
  ])('asks for a new selection when %s', async (_name, users) => {
    await selectAll()
    for (const uid of users) await signIn(uid, true)
    expect(screen.queryByText('Delete selected (2)')).toBeNull()
    fireEvent.click(screen.getByText('Select'))
    await tick(0)
    fireEvent.click(screen.getByText('Delete selected (0)'))
    await tick(5000)
    expect(window.confirm).not.toHaveBeenCalled()
    expect(deletes()).toEqual([])

    // With a new selection and a new confirmation it works, for whoever is there now.
    fireEvent.click(screen.getByText('Select all (2)'))
    fireEvent.click(screen.getByText('Delete selected (2)'))
    await tick(5000)
    const now = users[users.length - 1]
    expect(deletes()).toEqual([`${now} DELETE /v3/memories/a`, `${now} DELETE /v3/memories/b`])
  })

  it('ignores a click on an old selection before the other sign-in is announced', async () => {
    await selectAll()
    h.auth.currentUser = { uid: 'B' }
    localStorage.setItem('omi.lastSignedInUid', 'B')
    fireEvent.click(screen.getByText('Delete selected (2)'))
    await tick(5000)
    expect(window.confirm).not.toHaveBeenCalled()
    expect(deletes()).toEqual([])
  })

  it.each([1, 2])('drops the Select list when the account changes during page %i', async (page) => {
    let pages = 0
    h.onGet = () => {
      if (++pages === page) h.auth.currentUser = { uid: 'B' }
    }
    fireEvent.click(screen.getByText('Select'))
    await tick(0)
    expect(screen.queryByText('Select all (2)')).toBeNull()
    expect(h.sent).toEqual(Array(page).fill('A GET /v3/memories'))
  })

  it('reads and stores nothing as B after a run of A has ended', async () => {
    await selectAll()
    fireEvent.click(screen.getByText('Delete selected (2)'))
    await tick(100)
    expect(deletes()).toEqual(['A DELETE /v3/memories/a'])
    await signIn('B') // this device still belongs to A
    await tick(5000)
    expect(h.sent.filter((s) => s.startsWith('B'))).toEqual([])
    expect(localStorage.getItem('omi.cache.memories.A') ?? '').not.toContain('"uid":"B"')
    expect(h.toast).toHaveBeenCalledWith(
      'Deleted 1 of 2',
      expect.objectContaining({ body: '1 not tried, the account was signed out or changed.' })
    )
  })
})
