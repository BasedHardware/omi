// @vitest-environment jsdom
// The real Conversations page against a pretend server that stores rows the way the
// backend does: newest first, hidden rows included in the offset.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  act,
  cleanup,
  configure,
  fireEvent,
  render,
  screen,
  waitFor,
  within
} from '@testing-library/react'
import { useEffect } from 'react'
import { MemoryRouter, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import type { LocalConversation } from '../../../shared/types'

type Stored = {
  id: string
  title: string
  created_at: string
  folder_id?: string
  starred?: boolean
  status?: string
  hidden?: boolean
  body?: string
}
type Params = Record<string, string | number | boolean | undefined>

// Hundreds of real rows render slowly on a busy machine; waits still end at once.
vi.setConfig({ testTimeout: 30_000 })
configure({ asyncUtilTimeout: 10_000 })

const NOW = Date.parse('2026-06-30T12:00:00Z')
const HOUR = 3_600_000
const at = (hoursAgo: number): string => new Date(NOW - hoursAgo * HOUR).toISOString()

const server = {
  rows: [] as Stored[],
  result: 'completed',
  checks: 0,
  exposesHeaders: true,
  lists: [] as Params[],
  searches: [] as Params[],
  /** Called before each list answer; may throw or change the rows. */
  beforeList: null as null | ((params: Params) => void | Promise<void>),
  searchFails: false,
  searchCut: false,
  deleteFails: false
}
const unavailable = (): Error => new Error('Request failed with status code 503')

async function list(params: Params): Promise<{ data: unknown; headers: Record<string, string> }> {
  server.lists.push({ ...params })
  await server.beforeList?.(params)
  const { limit, offset } = params as { limit: number; offset: number }
  const matching = server.rows.filter(
    (r) =>
      (!params.starred || r.starred) &&
      (!params.folder_id || r.folder_id === params.folder_id) &&
      (!params.start_date || r.created_at >= params.start_date) &&
      (!params.end_date || r.created_at <= params.end_date)
  )
  const data: Stored[] = []
  let read = 0
  let skipped = 0
  for (const r of matching.slice(offset)) {
    read++
    if (r.hidden) skipped++
    else data.push(r)
    if (data.length >= limit || skipped >= 512) break
  }
  const hasMore = data.length >= limit || skipped >= 512
  if (limit > 50 && data.length < limit && hasMore) throw unavailable()
  return {
    data: data.map((r) => ({ ...r, structured: { title: r.title, overview: '' } })),
    headers: server.exposesHeaders
      ? { 'x-omi-has-more': String(hasMore), 'x-omi-conversation-page-size': String(read) }
      : {}
  }
}

vi.mock('../lib/apiClient', () => ({
  omiApi: {
    get: vi.fn((url: string, config: { params: Params }) => {
      if (url === '/v1/conversations/merge/job-1') {
        server.checks++
        if (server.result === 'gone') return Promise.reject({ response: { status: 404 } })
        if (server.result === 'offline') return Promise.reject(unavailable())
        const state = server.result
        return Promise.resolve({
          data: { state, terminal: !['queued', 'running'].includes(state) }
        })
      }
      const one = server.rows.find((r) => url === `/v1/conversations/${r.id}`)
      if (one) return Promise.resolve({ data: { ...one, structured: { title: one.title } } })
      if (url !== '/v1/conversations') return Promise.reject(new Error(`unexpected GET ${url}`))
      return list(config.params)
    }),
    post: vi.fn(async (url: string, body: Params) => {
      if (url === '/v1/conversations/merge') {
        const ids = body.conversation_ids as unknown as string[]
        if (server.result === 'rejected') throw unavailable()
        if (server.result === 'completed') {
          const old = server.rows.filter((r) => ids.includes(r.id))
          const oldest = old[old.length - 1]
          server.rows = server.rows.flatMap((r) =>
            r.id === oldest.id
              ? [
                  {
                    ...oldest,
                    id: 'merged',
                    title: 'Merged talk',
                    status: server.result,

                    starred: false,
                    folder_id: undefined
                  }
                ]
              : ids.includes(r.id)
                ? []
                : [r]
          )
        }
        if (server.result === 'legacy')
          return { data: { status: 'merging', conversation_ids: ids } }
        return { data: { job_id: 'job-1', status: 'merging', merged_conversation_id: 'merged' } }
      }
      server.searches.push(body)
      if (server.searchFails) throw unavailable()
      if (server.searchCut)
        return {
          data: { items: [], current_page: 1, per_page: body.per_page, total_pages: 1 },
          headers: { 'x-omi-list-truncated': 'true' }
        }
      const q = String(body.query).toLowerCase()
      const page = Number(body.page)
      const per = Number(body.per_page)
      const hits = server.rows.filter((r) => `${r.title} ${r.body ?? ''}`.toLowerCase().includes(q))
      const items = hits.slice((page - 1) * per, page * per)
      return {
        data: {
          items: items.map((r) => ({ ...r, structured: { title: r.title } })),
          current_page: page,
          per_page: per,
          total_pages: items.length >= per ? page + 1 : page
        }
      }
    }),
    patch: vi.fn(async () => ({ data: {} })),
    delete: vi.fn(async (url: string) => {
      if (server.deleteFails) throw unavailable()
      const id = url.split('/')[3].split('?')[0]
      server.rows = server.rows.filter((r) => r.id !== id)
      return { data: {} }
    })
  }
}))
vi.mock('../lib/sync/conversationSync', async (original) => ({
  ...(await original<typeof import('../lib/sync/conversationSync')>()),
  resyncConversation: vi.fn(),
  retryUnsyncedConversations: vi.fn(async () => false)
}))
vi.mock('../lib/conversations/folders', () => ({
  loadCachedFolders: async () => [],
  fetchFolders: async () => [{ id: 'work', name: 'Work', color: '#888888', icon: 'folder' }]
}))
vi.mock('../lib/analytics', () => ({ trackEvent: vi.fn() }))

import {
  clearPendingConversations,
  conversationsCache,
  invalidateConversationsCache,
  refreshCloudConversations
} from '../lib/pageCache'
import { ConversationDetail } from './ConversationDetail'
import { Conversations } from './Conversations'

const observers = new Set<{ el: Element | null; fire: () => void }>()
class FakeObserver {
  private entry: { el: Element | null; fire: () => void }
  constructor(cb: (entries: { isIntersecting: boolean }[]) => void) {
    this.entry = { el: null, fire: () => cb([{ isIntersecting: true }]) }
  }
  observe(el: Element): void {
    this.entry.el = el
    observers.add(this.entry)
  }
  disconnect(): void {
    observers.delete(this.entry)
  }
}
const canScroll = (): boolean => observers.size > 0
const scrollToEnd = (): Promise<void> =>
  act(async () => {
    ;[...observers].forEach((o) => o.fire())
  })
async function scrollThrough(): Promise<void> {
  for (let i = 0; i < 50 && canScroll(); i++) {
    await scrollToEnd()
    await settled()
  }
}
const settled = async (): Promise<void> => {
  await waitFor(() => {
    expect(document.querySelector('.skeleton')).toBeNull()
    expect(screen.queryByText('Loading older conversations…')).toBeNull()
    expect(screen.queryByText('Searching…')).toBeNull()
  })
  await act(async () => {})
}

const make = (count: number, from = 1): Stored[] =>
  Array.from({ length: count }, (_, i) => ({
    id: `c${from + i}`,
    title: `Talk ${from + i}`,
    created_at: at(from + i)
  }))
const local = (over: Partial<LocalConversation>): LocalConversation =>
  ({
    id: 'l1',
    kind: 'recording',
    title: 'Local note',
    transcript: 'words',
    startedAt: NOW,
    endedAt: NOW + 60_000,
    createdAt: NOW,
    syncState: 'local_only',
    ...over
  }) as LocalConversation
let locals: LocalConversation[] = []

const nav = { go: (_path: string): void => {} }
function Nav(): null {
  const navigate = useNavigate()
  useEffect(() => {
    nav.go = navigate
  }, [navigate])
  return null
}
function Detail(): React.JSX.Element {
  return <ConversationDetail conversationId={useParams().id!} />
}
// As in MainViews: a conversation's own page replaces the list, which unmounts.
const open = async (reopen = false): Promise<void> => {
  render(
    <MemoryRouter initialEntries={['/conversations']}>
      <Nav />
      <Routes>
        <Route path="/conversations" element={<Conversations />} />
        <Route path="/conversations/:id" element={<Detail />} />
      </Routes>
    </MemoryRouter>
  )
  if (reopen) await tick(0)
  else await settled()
}
const titles = (): string[] =>
  [...document.querySelectorAll('.truncate.text-sm.font-medium')].map((e) => e.textContent ?? '')
const header = (text: string): HTMLElement => screen.getByText(text)
const searchFor = async (text: string): Promise<void> => {
  fireEvent.change(screen.getByPlaceholderText('Search conversations…'), {
    target: { value: text }
  })
  await act(async () => {})
  await settled()
}

beforeEach(() => {
  vi.stubGlobal('IntersectionObserver', FakeObserver)
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  vi.spyOn(console, 'error').mockImplementation(() => {})
  localStorage.clear()
  localStorage.setItem('omi.lastSignedInUid', 'user-a')
  invalidateConversationsCache()
  clearPendingConversations()
  server.result = 'completed'
  server.checks = 0
  locals = []
  Object.assign(server, {
    rows: [],
    exposesHeaders: true,
    lists: [],
    searches: [],
    beforeList: null,
    searchFails: false,
    searchCut: false,
    deleteFails: false
  })
  ;(window as unknown as { omi: unknown }).omi = {
    listLocalConversations: async () => locals,
    updateLocalConversationSync: async () => {},
    deleteLocalConversation: async () => {},
    updateLocalConversationTitle: async () => {}
  }
})
afterEach(() => {
  vi.useRealTimers()
  cleanup()
  observers.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe.each([true, false])('every conversation is reachable (page headers: %s)', (headers) => {
  beforeEach(() => {
    server.exposesHeaders = headers
  })

  it.each([0, 99, 100, 101, 350])('%i conversations', async (count) => {
    server.rows = make(count)
    await open()
    expect(server.lists).toHaveLength(1)
    expect(titles()).toHaveLength(Math.min(count, 100))
    if (count === 0) expect(screen.getByText('No conversations yet')).toBeTruthy()
    if (count >= 100) header('100+ conversations')

    await scrollThrough()
    expect(titles()).toEqual(server.rows.map((r) => r.title))
    header(`${count} conversations`)
    // Read once, then nothing more to ask for.
    expect(canScroll()).toBe(false)
  })

  it('a delete between two pages leaves no conversation out', async () => {
    server.rows = make(350)
    await open()
    server.rows = server.rows.filter((r) => {
      const n = Number(r.id.slice(1))
      return n <= 20 || n > 60
    })
    await scrollThrough()
    const shown = new Set(titles())
    for (const r of server.rows) expect(shown.has(r.title)).toBe(true)
  })

  it('a new conversation between two pages shows once and pushes nothing out', async () => {
    server.rows = make(250)
    await open()
    server.rows = [{ id: 'new', title: 'Brand new', created_at: at(0) }, ...server.rows]
    await scrollToEnd()
    await settled()
    act(() => refreshCloudConversations())
    await waitFor(() => expect(titles()).toContain('Brand new'))
    await scrollThrough()
    expect(titles()).toEqual(server.rows.map((r) => r.title))
  })

  it('keeps the rows and the saved copy when page 3 fails, says so, and tries again', async () => {
    server.rows = make(350)
    await open()
    await scrollToEnd()
    await settled()
    const before = titles()
    const saved = localStorage.getItem('omi.cache.conversations.user-a')
    server.beforeList = () => {
      throw unavailable()
    }
    await scrollToEnd()
    await waitFor(() => screen.getByText('Could not load older conversations.'))
    expect(titles()).toEqual(before)
    header(`${before.length}+ conversations`)
    expect(localStorage.getItem('omi.cache.conversations.user-a')).toBe(saved)
    expect(canScroll()).toBe(false) // no retry loop

    server.beforeList = null
    fireEvent.click(screen.getByText('Try again'))
    await act(async () => {})
    await settled()
    await scrollThrough()
    expect(titles()).toHaveLength(350)
    expect(screen.queryByText('Could not load older conversations.')).toBeNull()
  })

  it('hidden rows between visible ones are skipped', async () => {
    server.rows = make(260).map((r, i) => (i % 3 === 1 ? { ...r, hidden: true } : r))
    await open()
    await scrollThrough()
    expect(titles()).toEqual(server.rows.filter((r) => !r.hidden).map((r) => r.title))
  })
})

it('goes on past a page with only hidden rows', async () => {
  server.rows = make(700).map((r, i) => (i >= 100 && i < 690 ? { ...r, hidden: true } : r))
  await open()
  await scrollThrough()
  expect(titles()).toHaveLength(110)
  header('110 conversations')
})

it('a server that cuts a page short without moving on is a failure, not the end', async () => {
  server.exposesHeaders = false
  server.rows = make(700).map((r, i) => (i >= 100 && i < 690 ? { ...r, hidden: true } : r))
  await open()
  await scrollToEnd()
  await waitFor(() => screen.getByText('Could not load older conversations.'))
  header('100+ conversations')
})

it('drops a page that arrives after the account changed', async () => {
  server.rows = make(250)
  await open()
  let release = (): void => {}
  server.beforeList = () => new Promise<void>((resolve) => (release = resolve))
  await scrollToEnd()
  server.beforeList = null
  const ofB = [{ id: 'b1', title: 'Second account', created_at: at(1) }]
  await act(async () => {
    // What teardownUserData does, then the new account is recorded.
    invalidateConversationsCache()
    localStorage.setItem('omi.lastSignedInUid', 'user-b')
    server.rows = ofB
    release()
  })
  await settled()
  await waitFor(() => expect(titles()).toEqual(['Second account']))
  expect(conversationsCache.rows?.map((r) => r.id)).toEqual(['b1'])
  expect(localStorage.getItem('omi.cache.conversations.user-b')).not.toContain('Talk')
})

it('sends the folder and date filters with every page', async () => {
  server.rows = make(500).map((r, i) => (i % 2 ? { ...r, folder_id: 'work' } : r))
  await open()
  fireEvent.click(await screen.findByText('Work'))
  await act(async () => {})
  await settled()
  fireEvent.click(screen.getByTitle('Filter by date'))
  server.lists = []
  fireEvent.change(document.querySelector('input[type=date]')!, { target: { value: '2026-06-01' } })
  await act(async () => {})
  await settled()
  await scrollThrough()
  expect(server.lists.length).toBeGreaterThan(2)
  for (const p of server.lists) {
    expect(p.folder_id).toBe('work')
    expect(p.start_date).toBe(new Date(2026, 5, 1).toISOString())
  }
  expect(titles()).toHaveLength(250)
})

describe('local conversations', () => {
  it('wait for the cloud pages around them, and a loaded twin hides its copy', async () => {
    server.rows = make(150)
    locals = [
      local({ id: 'old', title: 'Only here', createdAt: NOW - 120.5 * HOUR }),
      local({
        id: 'copy',
        title: 'Copy',
        createdAt: NOW - 140 * HOUR,
        syncState: 'done',
        cloudId: 'c140'
      })
    ]
    await open()
    expect(titles()).not.toContain('Only here')
    await scrollThrough()
    expect(titles().indexOf('Only here')).toBe(120)
    expect(titles()).not.toContain('Copy')
    header('151 conversations')
  })

  it('a synced copy whose cloud conversation is not loaded is not called unsynced', async () => {
    server.beforeList = () => {
      throw unavailable()
    }
    locals = [local({ syncState: 'done', cloudId: 'c1' })]
    await open()
    expect(titles()).toEqual(['Local note'])
    expect(screen.queryByText('Not synced')).toBeNull()
  })

  it('keep the loaded pages when one of them changes', async () => {
    server.rows = make(150)
    await open()
    await scrollThrough()
    locals = [local({ id: 'chat', kind: 'chat', title: 'A chat', messages: [] })]
    act(() => invalidateConversationsCache())
    await waitFor(() => expect(titles()).toContain('A chat'))
    expect(titles()).toHaveLength(151)
    expect(conversationsCache.next).toBeNull()
  })
})

describe('search', () => {
  it('finds a conversation that no loaded page has', async () => {
    server.rows = make(101)
    await open()
    await searchFor('Talk 101')
    expect(titles()).toEqual(['Talk 101'])
    header('1 conversation')
    expect(server.searches[0]).toEqual({
      query: 'Talk 101',
      page: 1,
      per_page: 50,
      include_discarded: false
    })
  })

  it('finds rows that exist only on this computer, by title and by what was said', async () => {
    locals = [
      local({ id: 'a', title: 'Garden plans' }),
      local({ id: 'b', title: 'Other', transcript: `${'x '.repeat(300)} garden` })
    ]
    await open()
    await searchFor('garden')
    expect(titles().sort()).toEqual(['Garden plans', 'Other'])
  })

  it('lists a hit once when its local copy matches too', async () => {
    server.rows = [...make(120), { id: 'deep', title: 'Garden cloud', created_at: at(500) }]
    locals = [
      local({
        title: 'Garden copy',
        syncState: 'done',
        cloudId: 'deep',
        createdAt: NOW - 500 * HOUR
      })
    ]
    await open()
    await searchFor('garden')
    expect(titles()).toEqual(['Garden cloud'])
  })

  it('reads further result pages on scroll and counts honestly', async () => {
    server.rows = make(400).map((r) => ({ ...r, body: 'garden' }))
    await open()
    await searchFor('garden')
    expect(titles()).toHaveLength(50)
    header('50+ conversations')
    await scrollThrough()
    expect(titles()).toHaveLength(400)
    header('400 conversations')
  })

  it('says it could not search, which is not "nothing found"', async () => {
    server.rows = make(120)
    server.searchFails = true
    await open()
    await searchFor('Talk 110')
    expect(screen.getByText('Could not search conversations')).toBeTruthy()
    expect(screen.queryByText('No matching conversations')).toBeNull()

    server.searchFails = false
    fireEvent.click(screen.getByText('Try again'))
    await act(async () => {})
    await settled()
    expect(titles()).toEqual(['Talk 110'])

    server.searchFails = true
    await searchFor('Talk 12')
    expect(titles()).toEqual(['Talk 12'])
    expect(
      screen.getByText('Showing local results — search is temporarily unavailable.')
    ).toBeTruthy()

    server.searchFails = false
    await searchFor('nothing like this')
    expect(screen.getByText('No matching conversations')).toBeTruthy()
  })

  it('an answer that was cut short is not "nothing found" either', async () => {
    server.rows = make(120)
    server.searchCut = true
    await open()
    await searchFor('Talk 110')
    expect(screen.getByText('Could not search conversations')).toBeTruthy()
    expect(screen.queryByText('No matching conversations')).toBeNull()

    server.searchCut = false
    fireEvent.click(screen.getByText('Try again'))
    await act(async () => {})
    await settled()
    expect(titles()).toEqual(['Talk 110'])
  })
})

describe('changes to an older row', () => {
  const selectAndDelete = async (title: string): Promise<void> => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    fireEvent.click(screen.getByTitle('Select conversations'))
    fireEvent.click(screen.getByText(title))
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(titles()).not.toContain(title)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5600)
    })
    vi.useRealTimers()
  }

  it('a deleted row leaves the list and the search at once and stays away', async () => {
    server.rows = make(150)
    await open()
    await searchFor('Talk 140')
    await selectAndDelete('Talk 140')
    expect(titles()).toEqual([])
    await searchFor('')
    await scrollThrough()
    expect(titles()).toHaveLength(149)
    expect(server.rows).toHaveLength(149)
  })

  it('a delete that fails brings an older row back', async () => {
    server.rows = make(150)
    server.deleteFails = true
    await open()
    await scrollThrough()
    await selectAndDelete('Talk 140')
    expect(titles()).toContain('Talk 140')
  })

  const goTo = async (path: string): Promise<void> => {
    act(() => nav.go(path))
    await settled()
  }
  const renameTo = async (title: string): Promise<void> => {
    fireEvent.click(await screen.findByTitle('Edit title'))
    fireEvent.change(await screen.findByLabelText('Conversation title'), {
      target: { value: title }
    })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    })
  }

  it('a rename, move or delete on its own page keeps the loaded pages', async () => {
    server.rows = make(250)
    await open()
    await scrollThrough()
    const reads = server.lists.length

    await goTo('/conversations/c180')
    expect(screen.queryByPlaceholderText('Search conversations…')).toBeNull()
    await renameTo('Renamed')
    await goTo('/conversations')
    expect(titles()).toHaveLength(250)
    expect(titles()[179]).toBe('Renamed')

    await goTo('/conversations/c181')
    fireEvent.click(await screen.findByLabelText('Move to folder'))
    await act(async () => {
      fireEvent.click(await screen.findByText('Work'))
    })
    expect(conversationsCache.rows?.find((r) => r.id === 'c181')?.folderId).toBe('work')

    await goTo('/conversations/c182')
    fireEvent.click(await screen.findByTitle('Delete conversation'))
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    })
    await settled()
    header('249 conversations')
    expect(titles()).not.toContain('Talk 182')
    expect(titles()[179]).toBe('Renamed')
    expect(server.lists).toHaveLength(reads)
  })

  it('a change made in the list is still there after opening another conversation', async () => {
    server.rows = make(150)
    await open()
    await scrollThrough()
    const row = (): HTMLElement => screen.getByText('Talk 140').closest('.group') as HTMLElement
    fireEvent.click(within(row()).getByLabelText('Star'))
    await goTo('/conversations/c1')
    await goTo('/conversations')
    expect(within(row()).getByLabelText('Unstar')).toBeTruthy()
  })

  it('a page still loading when the list closes does not undo a change', async () => {
    server.rows = make(250)
    await open()
    let release = (): void => {}
    server.beforeList = () => new Promise<void>((resolve) => (release = resolve))
    await scrollToEnd()
    server.beforeList = null
    act(() => nav.go('/conversations/c50'))
    await renameTo('Renamed')
    await act(async () => release())
    await goTo('/conversations')
    expect(titles()[49]).toBe('Renamed')
    await scrollThrough()
    expect(titles()).toHaveLength(250)
  })

  it('signing out still clears every loaded page', async () => {
    server.rows = make(150)
    await open()
    await scrollThrough()
    await goTo('/conversations/c140')
    await renameTo('Renamed')
    invalidateConversationsCache() // what teardownUserData calls
    expect(conversationsCache.rows).toBeNull()
    expect(conversationsCache.next).toBeUndefined()
    expect(conversationsCache.loaded).toBe(false)
  })

  it('merging older rows shows the merged conversation', async () => {
    server.rows = make(150)
    await open()
    await scrollThrough()
    const before = server.lists.length
    await mergePair(130)
    await tick()
    expect(titles()).toContain('Merged talk')
    expect(titles()).toHaveLength(149)
    expect(server.checks).toBe(1)
    expect(server.lists.length).toBeGreaterThan(before)
  })
})

it('asks once for an older page or a search, so a failure shows without a long wait', async () => {
  // apiClient's interceptor gives up once this count passes its maximum of 5 retries.
  const { omiApi } = await import('../lib/apiClient')
  server.rows = make(150)
  await open()
  await scrollToEnd()
  await settled()
  await searchFor('Talk')
  expect(vi.mocked(omiApi.get).mock.lastCall?.[1]).toMatchObject({ __retryCount: 5 })
  expect(vi.mocked(omiApi.post).mock.lastCall?.[2]).toMatchObject({ __retryCount: 5 })
})

async function mergePair(start = 1, hidden = true): Promise<void> {
  vi.useFakeTimers()
  fireEvent.click(screen.getByTitle('Select conversations'))
  fireEvent.click(screen.getByText('Talk ' + start))
  fireEvent.click(screen.getByText('Talk ' + (start + 1)))
  fireEvent.click(screen.getByRole('button', { name: 'Merge' }))
  await act(async () => {
    fireEvent.click(screen.getAllByRole('button', { name: /merge/i }).pop()!)
  })
  if (hidden) expect(titles()).not.toContain('Talk ' + start)
}
async function tick(ms = 2300): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}
describe('tracking the merge job', () => {
  beforeEach(() => {
    server.rows = make(3).map((r) => ({ ...r, starred: true, folder_id: 'work' }))
  })

  it.each(['default', 'Starred', 'Work'])(
    'refreshes %s from one terminal job read',
    async (view) => {
      await open()
      if (view !== 'default') {
        fireEvent.click(await screen.findByText(view))
        await settled()
      }
      const before = server.lists.length
      await mergePair()
      await tick()
      expect(titles()).toEqual(view === 'default' ? ['Merged talk', 'Talk 3'] : ['Talk 3'])
      expect(server.checks).toBe(1)
      expect(server.lists.length).toBeGreaterThan(before)
    }
  )

  it.each(['dead_letter', 'held', 'rolled_back'])(
    'restores the originals when the job is %s',
    async (result) => {
      server.result = result
      await open()
      await mergePair()
      await tick()
      expect(titles()).toEqual(['Talk 1', 'Talk 2', 'Talk 3'])
      expect(server.checks).toBe(1)
    }
  )

  it('retries a failed rollback reload without resurrecting a remote deletion', async () => {
    server.result = 'rolled_back'
    await open()
    await mergePair()
    server.rows.shift()
    server.beforeList = () => {
      throw unavailable()
    }
    await tick()
    expect(screen.getByText(/Could not refresh conversations after merge/)).toBeTruthy()
    expect(titles()).toEqual(['Talk 3'])
    await tick(5000)
    server.beforeList = null
    await tick(5000)
    expect(titles()).toEqual(['Talk 2', 'Talk 3'])
    expect(screen.queryByText(/Could not refresh conversations after merge/)).toBeNull()
    expect(server.checks).toBe(1)
  })

  it('keeps legacy sources hidden through partial cleanup and stops after the last one disappears', async () => {
    server.result = 'legacy'
    await open()
    await mergePair()
    await tick()
    expect(titles()).toEqual(['Talk 3'])
    server.rows.shift()
    await tick()
    expect(titles()).toEqual(['Talk 3'])
    server.rows[0] = { ...server.rows[0], id: 'merged', title: 'Merged talk' }
    await tick()
    expect(titles()).toEqual(['Merged talk', 'Talk 3'])
    const reads = server.lists.length
    await tick(15000)
    expect(server.lists).toHaveLength(reads)
    expect(server.checks).toBe(0)
  })

  it('checks older pages even when the current folder excludes the legacy sources', async () => {
    server.result = 'legacy'
    server.rows = make(150)
    await open()
    await scrollThrough()
    await mergePair(130)
    fireEvent.click(screen.getByText('Work'))
    await tick()
    expect(server.lists.at(-1)?.offset).toBeGreaterThan(0)
    expect(server.lists.at(-1)?.folder_id).toBeUndefined()
    fireEvent.click(screen.getAllByText('All').at(-1)!)
    await tick()
    expect(conversationsCache.merge).not.toBeNull()
    server.rows.splice(129, 2, { ...server.rows[130], id: 'merged', title: 'Merged talk' })
    await tick()
    expect(titles()).toContain('Merged talk')
    expect(titles()).not.toContain('Talk 130')
    expect(titles()).not.toContain('Talk 131')
  })

  it('bounds legacy polling across a failed read and reopening the list', async () => {
    server.result = 'legacy'
    await open()
    await mergePair()
    server.beforeList = () => {
      throw unavailable()
    }
    await tick()
    server.beforeList = null
    await tick(4400)
    cleanup()
    const reads = server.lists.length
    await tick(10000)
    expect(server.lists).toHaveLength(reads)
    await open(true)
    await tick(4400)
    expect(titles()).toEqual(['Talk 3'])
    await tick()
    expect(titles()).toEqual(['Talk 1', 'Talk 2', 'Talk 3'])
    expect(conversationsCache.merge).toBeNull()
  })

  it.each(['running', 'legacy'])(
    'blocks a second merge while a %s merge is pending',
    async (result) => {
      server.rows = make(4)
      server.result = result
      await open()
      await mergePair()
      await tick()
      fireEvent.click(screen.getByTitle('Select conversations'))
      fireEvent.click(screen.getByText('Talk 3'))
      fireEvent.click(screen.getByText('Talk 4'))
      const button = screen.getByRole('button', { name: 'Merge' })
      expect(button.hasAttribute('disabled')).toBe(true)
      fireEvent.click(button)
      expect(screen.queryByText('Merge 2 conversations?')).toBeNull()
      expect(titles()).toEqual(['Talk 3', 'Talk 4'])
      server.rows = [
        { ...server.rows[1], id: 'merged', title: 'Merged talk' },
        ...server.rows.slice(2)
      ]
      server.result = 'completed'
      await tick()
      expect(titles()).toEqual(['Merged talk', 'Talk 3', 'Talk 4'])
      expect(button.hasAttribute('disabled')).toBe(false)
      expect(server.checks).toBe(result === 'legacy' ? 0 : 2)
    }
  )

  it('restores on admission rejection without polling', async () => {
    server.result = 'rejected'
    await open()
    await mergePair(1, false)
    await tick()
    expect(titles()).toEqual(['Talk 1', 'Talk 2', 'Talk 3'])
    expect(server.checks).toBe(0)
  })

  it('does not request a missing target while queued or preparing, even after repeated refreshes', async () => {
    server.result = 'queued'
    await open()
    await mergePair()
    await tick(11000)
    server.result = 'running'
    act(() => refreshCloudConversations())
    await tick(5000)
    expect(titles()).toEqual(['Talk 3'])
    server.result = 'offline'
    await tick()
    expect(titles()).toEqual(['Talk 3'])
    server.result = 'completed'
    server.rows = [{ ...server.rows[1], id: 'merged', title: 'Merged talk' }, server.rows[2]]
    await tick()
    expect(titles()).toEqual(['Merged talk', 'Talk 3'])
    const { omiApi } = await import('../lib/apiClient')
    expect(
      vi.mocked(omiApi.get).mock.calls.some(([url]) => url === '/v1/conversations/merged')
    ).toBe(false)
  })

  it.each(['gone', 'running'])('reloads on job expiry (first read %s)', async (state) => {
    server.result = state
    await open()
    await mergePair()
    if (state === 'running') await tick()
    server.result = 'gone'
    server.rows.shift()
    await tick(14000)
    expect(titles()).toEqual(['Talk 2', 'Talk 3'])
    expect(server.checks).toBe(state === 'running' ? 2 : 1)
  })

  it('keeps a source deleted on another device absent after failure, including in search', async () => {
    server.result = 'running'
    await open()
    await searchFor('Talk')
    await mergePair()
    server.rows.shift()
    server.result = 'dead_letter'
    await tick()
    expect(titles()).toEqual(['Talk 2', 'Talk 3'])
    cleanup()
    await open(true)
    expect(titles()).toEqual(['Talk 2', 'Talk 3'])
  })

  it.each(['detail', 'list', 'undo', 'failure'])(
    'keeps only successful deletes across a failed merge and reopening the list (%s)',
    async (action) => {
      server.result = 'dead_letter'
      await open()
      await mergePair()
      await tick()
      server.rows = make(3)
      expect(titles()).toContain('Talk 1')

      if (action === 'detail') {
        await act(async () => nav.go('/conversations/c1'))
        fireEvent.click(screen.getByTitle('Delete conversation'))
        await act(async () => {
          fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
        })
      } else {
        server.deleteFails = action === 'failure'
        fireEvent.click(screen.getByTitle('Select conversations'))
        fireEvent.click(screen.getByText('Talk 1'))
        fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
        if (action === 'undo') fireEvent.click(screen.getByText('Undo'))
        await tick(5600)
      }
      cleanup()
      await open(true)
      const deleted = action === 'detail' || action === 'list'
      expect(server.rows.some((r) => r.id === 'c1')).toBe(!deleted)
      expect(titles()).toEqual(deleted ? ['Talk 2', 'Talk 3'] : ['Talk 1', 'Talk 2', 'Talk 3'])
    }
  )

  it('drops a pre-merge list response arriving after the terminal reload', async () => {
    await open()
    vi.useFakeTimers()
    let release!: () => void
    server.beforeList = () =>
      new Promise<void>((resolve) => {
        release = resolve
      })
    act(() => refreshCloudConversations())
    await tick(500)
    server.beforeList = null
    await mergePair()
    await tick()
    expect(titles()).toEqual(['Merged talk', 'Talk 3'])
    server.rows = make(3)
    await act(async () => release())
    expect(titles()).toEqual(['Merged talk', 'Talk 3'])
  })

  it('refreshes through an already-loaded older page when a completed merge rolls back', async () => {
    server.rows = make(150)
    await open()
    await scrollThrough()
    await mergePair(130)
    await tick()
    expect(titles()).toContain('Merged talk')
    server.rows = make(150)
    server.result = 'rolled_back'
    act(() => refreshCloudConversations())
    await tick(500)
    expect(titles()).toEqual(server.rows.map((r) => r.title))
  })

  it('continues across leaving and reopening the list', async () => {
    await open()
    await mergePair()
    cleanup()
    await tick(5000)
    expect(server.checks).toBe(0)
    await open(true)
    expect(titles()).toEqual(['Talk 3'])
    await tick()
    expect(titles()).toEqual(['Merged talk', 'Talk 3'])
    expect(server.checks).toBe(1)
  })

  it('does not replace a folder when an earlier first page is slow', async () => {
    await open()
    await mergePair()
    let release!: () => void
    server.beforeList = () =>
      new Promise<void>((resolve) => {
        release = resolve
      })
    act(() => refreshCloudConversations())
    await tick(500)
    server.beforeList = null
    fireEvent.click(screen.getByText('Work'))
    await tick()
    expect(titles()).toEqual(['Talk 3'])
    await act(async () => release())
    expect(titles()).toEqual(['Talk 3'])
    expect(server.checks).toBe(1)
  })

  it('drops the pending work on account switch, including when switching back', async () => {
    await open()
    await mergePair()
    await act(async () => {
      invalidateConversationsCache()
      clearPendingConversations()
      localStorage.setItem('omi.lastSignedInUid', 'user-b')
      server.rows = make(2)
    })
    await tick()
    expect(titles()).toEqual(['Talk 1', 'Talk 2'])
    cleanup()
    localStorage.setItem('omi.lastSignedInUid', 'user-a')
    await open(true)
    await tick()
    expect(titles()).toEqual(['Talk 1', 'Talk 2'])
    expect(server.checks).toBe(0)
  })
})
