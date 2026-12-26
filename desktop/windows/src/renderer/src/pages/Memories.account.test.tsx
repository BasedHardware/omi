// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { Memory } from '../hooks/useMemories'
import { reconcileAccountForSignIn } from '../lib/authTeardown'
import { cache, publish, resetMemoriesCache } from '../lib/memoriesCache'
import { endSessions } from '../lib/ownerGuard'

// Both accounts hold the same text, so the same ids. Whatever A clicked must never reach B.
// The page stays mounted here, as it does while the app is still switching accounts.
type Config = { __canSend?: () => boolean; params?: { offset?: number } }
type User = { uid: string } | null
const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  listeners: new Set<(user: { uid: string } | null) => void>(),
  sent: [] as string[],
  content: {} as Record<string, string>,
  slow: [] as number[],
  onGet: (): void | Promise<void> => {},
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
        await h.onGet()
        const rows = [mem('a', who), mem('b', who)]
        const wait = config?.params?.offset ? undefined : h.slow.shift()
        if (wait) {
          await new Promise((r) => setTimeout(r, wait))
          return { data: [mem('a', who), mem('b', who)] } // as it is when the answer leaves
        }
        return { data: config?.params?.offset ? [] : rows }
      },
      delete: async (path: string, config?: Config) => send('DELETE', path, config),
      post: async (path: string, _body: unknown, config?: Config) => send('POST', path, config),
      patch: async (path: string, _body: unknown, config?: Config) => send('PATCH', path, config)
    }
  }
})

import { Memories } from './Memories'

function mem(id: string, uid = 'A'): Record<string, string> {
  const at = '2026-01-01T00:00:00Z'
  return { id, uid, content: h.content[id] ?? `Memory ${id}`, created_at: at, updated_at: at }
}
const deletes = (): string[] => h.sent.filter((s) => s.includes('DELETE'))
const tick = (ms: number): Promise<void> =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
/** `ready`: the app has finished switching this device to the account. */
async function signIn(uid: string | null, ready = false): Promise<void> {
  h.auth.currentUser = uid ? { uid } : null
  await act(async () => h.listeners.forEach((fn) => fn(h.auth.currentUser)))
  if (uid && ready) await act(() => reconcileAccountForSignIn(uid))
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
    h.slow.length = 0
    h.content = {}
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
      await act(() => reconcileAccountForSignIn('B'))
      act(() => publish([mem('a', 'B'), mem('b', 'B')] as unknown as Memory[]))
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
    await act(() => reconcileAccountForSignIn('B'))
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

  it.each(['a single delete', 'a selection'])(
    'drops %s when the person starts to sign out',
    async (what) => {
      if (what === 'a selection') await selectAll()
      else {
        await clickDelete('a')
        await tick(4000)
      }
      let over = (): void => {}
      act(() => (over = endSessions()))
      expect(screen.queryByText('Undo')).toBeNull()
      expect(screen.queryByText('Delete selected (2)')).toBeNull()
      await tick(6000)
      act(over)
      expect(deletes()).toEqual([])
    }
  )

  it.each(['the text', 'the visibility', 'the deletion', 'a draft'])(
    'sends %s for nobody else when the other sign-in is not announced yet',
    async (what) => {
      if (what === 'a draft') {
        fireEvent.click(screen.getByText('New'))
        fireEvent.change(screen.getByPlaceholderText(/Something Omi should remember/), {
          target: { value: 'Only for A' }
        })
      } else fireEvent.click(screen.getByText('Memory a'))
      if (what === 'the text') {
        fireEvent.click(screen.getByTitle('Click to edit'))
        fireEvent.change(screen.getByRole('dialog').querySelector('textarea')!, {
          target: { value: 'Only for A' }
        })
      }
      h.auth.currentUser = { uid: 'B' }
      await act(() => reconcileAccountForSignIn('B'))
      h.sent.length = 0
      if (what === 'the text' || what === 'a draft') fireEvent.click(screen.getByText('Save'))
      if (what === 'the visibility') fireEvent.click(screen.getByLabelText(/public visibility/))
      if (what === 'the deletion') fireEvent.click(screen.getByLabelText('Delete memory'))
      await tick(6000)
      expect(h.sent).toEqual([])
      expect(h.toast).toHaveBeenCalled()
      if (what === 'a draft') expect(screen.queryByText('Only for A')).toBeNull()
    }
  )

  it('clears the search and what is shown the moment another account signs in', async () => {
    fireEvent.change(screen.getByPlaceholderText(/Search/), { target: { value: 'Memory a' } })
    expect(screen.getByText('Memory a')).toBeTruthy()
    await signIn('B') // this device still belongs to A
    expect(screen.queryByText('Memory a')).toBeNull()
    expect((screen.getByPlaceholderText(/Search/) as HTMLInputElement).value).toBe('')
    expect(h.sent).toEqual([])
  })

  it('loads the list again when a sign-out fails', async () => {
    let over = (): void => {}
    act(() => (over = endSessions()))
    expect(screen.queryByText('Memory a')).toBeNull()
    act(over)
    await tick(0)
    expect(screen.getByText('Memory a')).toBeTruthy()
  })

  it('keeps an open draft and an open memory from the next account', async () => {
    fireEvent.click(screen.getByText('New'))
    const box = (): HTMLElement | null =>
      screen.queryByPlaceholderText('Something Omi should remember about you…')
    fireEvent.change(box()!, { target: { value: 'Only for A' } })
    fireEvent.click(screen.getByText('Memory a'))
    expect(screen.getByRole('dialog')).toBeTruthy()
    await signIn('B')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(box()).toBeNull()
    fireEvent.click(screen.getByText('New'))
    expect((box() as HTMLTextAreaElement).value).toBe('')
  })
})

describe('Memories — opened while the app is still switching accounts', () => {
  const stored = (uid: string): string => localStorage.getItem(`omi.cache.memories.${uid}`) ?? ''
  let wiped = (): void => {}
  beforeEach(async () => {
    vi.useFakeTimers()
    localStorage.clear()
    h.sent.length = 0
    h.slow.length = 0
    h.content = {}
    h.onGet = () => {}
    resetMemoriesCache()
    await signIn('A', true)
    window.omi = {
      wipeUserData: () => new Promise<void>((resolve) => (wiped = resolve))
    } as unknown as typeof window.omi
  })
  afterEach(() => {
    cleanup()
    delete (window as { omi?: unknown }).omi
    vi.useRealTimers()
  })
  const open = async (): Promise<void> => {
    render(
      <MemoryRouter>
        <Memories />
      </MemoryRouter>
    )
    await tick(0)
  }

  it('waits for the switch, then loads the list of the new account once', async () => {
    await signIn('B')
    const switching = reconcileAccountForSignIn('B')
    await open()
    await tick(5000)
    expect(h.sent).toEqual([])
    expect(stored('A')).toBe('')
    wiped()
    await act(() => switching)
    await tick(0)
    expect(h.sent).toEqual(Array(2).fill('B GET /v3/memories')) // the list and the end of it
    expect(stored('B')).toContain('"uid":"B"')
    expect(screen.getByText('Memory a')).toBeTruthy()
  })

  it('loads the list of the first account when that one comes back', async () => {
    await signIn('B')
    const toB = reconcileAccountForSignIn('B')
    await open()
    await signIn('A')
    const back = reconcileAccountForSignIn('A')
    await tick(1000)
    wiped()
    await act(() => toB)
    await tick(0)
    expect(h.sent).toEqual([])
    wiped()
    await act(() => back)
    await tick(0)
    expect(h.sent).toEqual(Array(2).fill('A GET /v3/memories'))
    expect(stored('B')).toBe('')
    expect(stored('A')).not.toContain('"uid":"B"')
  })

  it('drops a first list that was on its way when the account left and came back', async () => {
    h.slow.push(2000)
    await open()
    await signIn('B')
    h.content.a = 'Newer text'
    await signIn('A')
    await tick(100)
    expect(screen.getByText('Newer text')).toBeTruthy()
    h.content.a = 'Late answer'
    await tick(3000)
    expect(screen.queryByText('Late answer')).toBeNull()
  })

  it('reads nothing when the account signs out while the page is open', async () => {
    await open()
    h.sent.length = 0
    resetMemoriesCache()
    await signIn(null)
    await tick(1000)
    expect(h.sent).toEqual([])
  })
})

describe('Memories — only the text that was ticked or clicked is deleted', () => {
  beforeEach(async () => {
    vi.useFakeTimers()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    h.sent.length = 0
    h.slow.length = 0
    h.content = {}
    h.onGet = () => {}
    h.toast.mockClear()
    await signIn('A', true)
    act(() => publish([mem('a'), mem('b')] as unknown as Memory[]))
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

  it('drops a slow list that arrives after Done and a newer Select', async () => {
    h.slow.push(2000)
    fireEvent.click(screen.getByText('Select'))
    await tick(100)
    fireEvent.click(screen.getByText('Done'))
    fireEvent.click(screen.getByText('Select'))
    await tick(100)
    fireEvent.click(screen.getByText('Memory a'))
    h.content.a = 'Unseen text'
    await tick(3000)
    expect(screen.queryByText('Unseen text')).toBeNull()
    expect(screen.queryByText('Loading all…')).toBeNull()
    fireEvent.click(screen.getByText('Delete selected (1)'))
    await tick(3000)
    expect(deletes()).toEqual([])
    expect(h.toast).toHaveBeenCalledWith(
      'Nothing was deleted',
      expect.objectContaining({ body: '1 had changed or were already gone.' })
    )
  })

  it('says nothing about a list that failed after Done', async () => {
    let fail = (_: Error): void => {}
    h.onGet = () => new Promise((_, reject) => (fail = reject))
    fireEvent.click(screen.getByText('Select'))
    fireEvent.click(screen.getByText('Done'))
    await tick(0)
    fail(new Error('offline'))
    await tick(100)
    expect(h.toast).not.toHaveBeenCalled()
  })

  it('goes by the text at the time of the tick, also with Select all', async () => {
    await selectAll()
    h.content.b = 'Changed on the phone'
    fireEvent.click(screen.getByText('Delete selected (2)'))
    await tick(5000)
    expect(deletes()).toEqual(['A DELETE /v3/memories/a'])
  })

  it('leaves a single memory alone that was changed during the Undo time', async () => {
    await clickDelete('a')
    await tick(2000)
    h.content.a = 'Changed on the phone'
    await tick(4000)
    expect(deletes()).toEqual([])
    expect(screen.getByText('Changed on the phone')).toBeTruthy()
    expect(h.toast.mock.calls.map((c) => c[0])).toEqual(['Memory not deleted'])
  })
})
