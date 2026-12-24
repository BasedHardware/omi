// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { ToastHost } from '../components/ui/ToastHost'
import { Conversations } from './Conversations'
import {
  conversationsCache,
  refreshCloudConversations,
  type ConversationRow
} from '../lib/pageCache'

const h = vi.hoisted(() => ({ get: vi.fn(), del: vi.fn(), patch: vi.fn(), local: vi.fn() }))
const session = vi.hoisted(() => ({ currentUser: { uid: 'owner' } }))
vi.mock('../lib/firebase', () => ({ auth: session }))
vi.mock('../lib/apiClient', () => ({ omiApi: { get: h.get, delete: h.del, patch: h.patch } }))
vi.mock('../lib/analytics', () => ({ trackEvent: vi.fn() }))
vi.mock('../lib/conversations/folders', () => ({
  fetchFolders: async () => [],
  loadCachedFolders: async () => []
}))
vi.mock('../lib/sync/conversationSync', () => ({ retryUnsyncedConversations: async () => false }))

function row(id: string): ConversationRow {
  return { id, title: id, source: 'cloud', preview: '', subtitle: '', sortAt: 1000 }
}
beforeEach(() => {
  vi.resetAllMocks()
  session.currentUser = { uid: 'owner' }
  vi.useFakeTimers()
  vi.spyOn(console, 'error').mockImplementation(() => {})
  localStorage.setItem('omi.lastSignedInUid', 'owner')
  vi.stubGlobal('omi', { listLocalConversations: async () => [], deleteLocalConversation: h.local })
  conversationsCache.loaded = true
  conversationsCache.rows = [row('Alpha'), row('Beta')]
  h.get.mockResolvedValue({ data: [] })
})
afterEach(() => {
  for (const button of screen.queryAllByLabelText('Dismiss')) fireEvent.click(button)
  cleanup()
  localStorage.clear()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  vi.restoreAllMocks()
})
function mount(): void {
  render(
    <MemoryRouter initialEntries={['/conversations']}>
      <Conversations />
      <ToastHost />
    </MemoryRouter>
  )
}
const expire = async (): Promise<void> => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(5000)
  })
}
function removeFirst(): void {
  fireEvent.click(screen.getAllByLabelText('Delete')[0])
  expect(screen.queryByText('Alpha')).toBeNull()
}
function removeAll(): void {
  fireEvent.click(screen.getByTitle('Select conversations'))
  fireEvent.click(screen.getByText('Select all'))
  fireEvent.click(screen.getByText('Delete'))
}
it('restores a declined 409 and shows an error', async () => {
  h.del.mockRejectedValue({ response: { status: 409 } })
  mount()
  removeFirst()
  await expire()
  expect(screen.getByText('Alpha')).toBeTruthy()
  expect(screen.getByText('Delete failed')).toBeTruthy()
  expect(h.del).toHaveBeenCalledWith(
    '/v1/conversations/Alpha?cascade=true',
    expect.objectContaining({ headers: { 'X-Omi-Delete-Intent': 'manual' } })
  )
})
it('restores only failed members of a batch, including in the shared cache', async () => {
  h.del.mockResolvedValueOnce({}).mockRejectedValueOnce(Error('offline'))
  mount()
  removeAll()
  await expire()
  expect(screen.queryByText('Alpha')).toBeNull()
  expect(screen.getByText('Beta')).toBeTruthy()
  expect(conversationsCache.rows?.map((row) => row.id)).toEqual(['Beta'])
  expect(screen.getByText(/Could not delete 1 of 2 conversations/)).toBeTruthy()
})
it('keeps a newer title and a new conversation that arrived before the failure', async () => {
  h.get.mockResolvedValue({
    data: [
      { id: 'Alpha', structured: { title: 'Edited' } },
      { id: 'New', structured: { title: 'Fresh row' } }
    ]
  })
  h.del.mockRejectedValue(Error('offline'))
  mount()
  removeFirst()
  await act(async () => {
    refreshCloudConversations()
    await vi.advanceTimersByTimeAsync(400)
  })
  await expire()
  expect(screen.getByText('Edited')).toBeTruthy()
  expect(screen.getByText('Fresh row')).toBeTruthy()
  expect(screen.queryByText('Alpha')).toBeNull()
})
it('does not send after switching accounts in the undo window', async () => {
  mount()
  removeFirst()
  session.currentUser = { uid: 'other' }
  localStorage.setItem('omi.lastSignedInUid', 'other')
  await expire()
  expect(h.del).not.toHaveBeenCalled()
  expect(screen.queryByText('Alpha')).toBeNull()
  expect(screen.queryByText('Delete failed')).toBeNull()
})
it('stops the batch and never restores the old account after a switch mid-request', async () => {
  let fail!: (reason: Error) => void
  h.del.mockReturnValueOnce(
    new Promise((_, reject) => {
      fail = reject
    })
  )
  mount()
  removeAll()
  await expire()
  session.currentUser = { uid: 'other' }
  localStorage.setItem('omi.lastSignedInUid', 'other')
  h.get.mockResolvedValue({ data: [{ id: 'Other', structured: { title: 'Other' } }] })
  await act(async () => {
    refreshCloudConversations()
    await vi.advanceTimersByTimeAsync(400)
  })
  await act(async () => {
    fail(Error('409'))
  })
  expect(h.del).toHaveBeenCalledTimes(1)
  expect(screen.queryByText('Delete failed')).toBeNull()
  expect(screen.getByText('Other')).toBeTruthy()
  expect(screen.queryByText('Alpha')).toBeNull()
  expect(screen.queryByText('Beta')).toBeNull()
})
it('Undo never sends a request', async () => {
  mount()
  removeFirst()
  fireEvent.click(screen.getByText('Undo'))
  await expire()
  expect(h.del).not.toHaveBeenCalled()
  expect(screen.getByText('Alpha')).toBeTruthy()
})

it('does not delete as a replacement Firebase user even before the cache uid changes', async () => {
  mount()
  removeFirst()
  session.currentUser = { uid: 'other' }
  await expire()
  expect(h.del).not.toHaveBeenCalled()
  expect(screen.queryByText('Alpha')).toBeNull()
})
it('passes a Firebase session guard through to the request interceptor', async () => {
  mount()
  removeFirst()
  await expire()
  const { omiApi } = await vi.importActual<typeof import('../lib/apiClient')>('../lib/apiClient')
  const [path, config] = h.del.mock.calls[0]
  const adapter = vi.fn()
  const getIdToken = vi.fn(async () => {
    session.currentUser = { uid: 'other' }
    return 'synthetic'
  })
  Object.assign(session.currentUser, { getIdToken })
  await expect(omiApi.delete(path, { ...config, adapter })).rejects.toThrow('Request owner changed')
  expect(getIdToken).toHaveBeenCalledOnce()
  expect(adapter).not.toHaveBeenCalled()
})
it.each([false, true])(
  'accepts a late refresh after a 409 and excludes successful deletes (batch %s)',
  async (batch) => {
    let finish!: (r: unknown) => void
    h.get.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve
      })
    )
    h.del.mockRejectedValueOnce({ response: { status: 409 } }).mockResolvedValueOnce({})
    mount()
    if (batch) removeAll()
    else removeFirst()
    await act(async () => {
      refreshCloudConversations()
      await vi.advanceTimersByTimeAsync(400)
    })
    await expire()
    expect(screen.getByText('Delete failed')).toBeTruthy()
    await act(async () =>
      finish({
        data: [
          { id: 'Alpha', structured: { title: 'Edited' } },
          { id: 'Beta', structured: { title: 'Beta' } },
          { id: 'New', structured: { title: 'Fresh row' } }
        ]
      })
    )
    expect(screen.getByText('Edited')).toBeTruthy()
    expect(screen.getByText('Fresh row')).toBeTruthy()
    expect(screen.queryByText('Alpha')).toBeNull()
    expect(!!screen.queryByText('Beta')).toBe(!batch)
    expect(conversationsCache.rows?.map((r) => r.title)).toEqual(
      batch ? ['Edited', 'Fresh row'] : ['Edited', 'Beta', 'Fresh row']
    )
  }
)

it.each(['cloud', 'local'])(
  'skips sync adoption if owner changes during the %s read',
  async (phase) => {
    const update = vi.fn()
    const local = [
      {
        id: 'B-local',
        startedAt: 1000,
        endedAt: 2000,
        syncState: 'unconfirmed',
        segments: [{ text: 'hi' }]
      }
    ]
    const cloud = {
      data: [
        {
          id: 'A-cloud',
          source: 'desktop',
          started_at: new Date(1000).toISOString(),
          finished_at: new Date(2000).toISOString()
        }
      ]
    }
    const change = () => {
      session.currentUser = { uid: 'other' }
      localStorage.setItem('omi.lastSignedInUid', 'other')
    }
    const read = vi.fn(async () => {
      if (phase === 'local') change()
      return local
    })
    vi.stubGlobal('omi', { listLocalConversations: read, updateLocalConversationSync: update })
    h.get.mockImplementation(async () => {
      if (phase === 'cloud') change()
      return cloud
    })
    mount()
    await act(async () => {
      refreshCloudConversations()
      await vi.advanceTimersByTimeAsync(400)
    })
    expect(h.get).toHaveBeenCalledOnce()
    expect(update).not.toHaveBeenCalled()
    if (phase === 'cloud') expect(read).not.toHaveBeenCalled()
  }
)
it('keeps a full edited snapshot through a later truncated refresh and 409', async () => {
  h.del.mockRejectedValueOnce({ response: { status: 409 } })
  h.get
    .mockResolvedValueOnce({
      data: [
        { id: 'Beta', structured: { title: 'Beta' } },
        { id: 'Alpha', structured: { title: 'Edited' } },
        { id: 'New', structured: { title: 'Fresh' } }
      ]
    })
    .mockResolvedValueOnce({
      data: [
        { id: 'Alpha', structured: { title: 'Alpha' } },
        { id: 'New', structured: { title: 'Fresh' } }
      ],
      headers: { 'X-Omi-List-Truncated': ' True ' }
    })
  mount()
  removeFirst()
  for (let i = 0; i < 2; i++)
    await act(async () => {
      refreshCloudConversations()
      await vi.advanceTimersByTimeAsync(400)
    })
  await expire()
  expect(h.get).toHaveBeenCalledTimes(2)
  expect(screen.getByText('Delete failed')).toBeTruthy()
  expect(conversationsCache.rows?.map((r) => r.title)).toEqual(['Beta', 'Edited', 'Fresh'])
  expect(screen.getByText('Edited')).toBeTruthy()
  expect(screen.getByText('Beta')).toBeTruthy()
  expect(screen.getByText('Fresh')).toBeTruthy()
})
it('adds fresh rows from a truncated response without reverting edits or dropping omitted rows', async () => {
  h.del.mockRejectedValueOnce({ response: { status: 409 } })
  h.get
    .mockResolvedValueOnce({
      data: [
        { id: 'Beta', structured: { title: 'Beta' } },
        { id: 'Alpha', structured: { title: 'Edited' } }
      ]
    })
    .mockResolvedValueOnce({
      data: [{ id: 'New', structured: { title: 'Fresh' } }],
      headers: { 'X-Omi-List-Truncated': 'true' }
    })
  mount()
  removeFirst()
  for (let i = 0; i < 2; i++)
    await act(async () => {
      refreshCloudConversations()
      await vi.advanceTimersByTimeAsync(400)
    })
  await expire()
  expect(conversationsCache.rows?.map((r) => r.title)).toEqual(['Beta', 'Edited', 'Fresh'])
  expect(screen.getByText('Fresh')).toBeTruthy()
})

async function renameFirst(): Promise<void> {
  fireEvent.click(screen.getAllByLabelText('Rename')[0])
  const field = screen.getByDisplayValue('Alpha')
  fireEvent.change(field, { target: { value: 'Edited' } })
  await act(async () => {
    fireEvent.keyDown(field, { key: 'Enter' })
  })
  expect(h.patch).toHaveBeenCalledWith('/v1/conversations/Alpha/title', null, {
    params: { title: 'Edited' }
  })
}

it.each([false, true])(
  'preserves a successful inline rename through a rejected delete (206 %s)',
  async (partial) => {
    h.patch.mockResolvedValueOnce({})
    h.del.mockRejectedValueOnce({ response: { status: 409 } })
    mount()
    await renameFirst()
    expect(screen.getByText('Edited')).toBeTruthy()
    fireEvent.click(screen.getAllByLabelText('Delete')[0])
    if (partial) {
      h.get.mockResolvedValueOnce({
        status: 206,
        data: [{ id: 'Alpha', structured: { title: 'Alpha' } }]
      })
      await act(async () => {
        refreshCloudConversations()
        await vi.advanceTimersByTimeAsync(400)
      })
    }
    await expire()
    expect(screen.getByText('Delete failed')).toBeTruthy()
    expect(screen.getByText('Edited')).toBeTruthy()
    expect(conversationsCache.rows?.map((r) => r.title)).toEqual(['Edited', 'Beta'])
  }
)
it('does not roll a rejected rename back over a newer cloud edit', async () => {
  let fail!: (reason: Error) => void
  h.patch.mockReturnValueOnce(
    new Promise((_, reject) => {
      fail = reject
    })
  )
  mount()
  await renameFirst()
  h.get.mockResolvedValue({ data: [{ id: 'Alpha', structured: { title: 'Newer' } }] })
  await act(async () => {
    refreshCloudConversations()
    await vi.advanceTimersByTimeAsync(400)
    fail(Error('409'))
  })
  expect(screen.getByText('Newer')).toBeTruthy()
  expect(conversationsCache.rows?.map((r) => r.title)).toEqual(['Newer'])
})
