// @vitest-environment jsdom
import { StrictMode } from 'react'
import { describe, it, expect, vi, beforeEach, afterEach, beforeAll, afterAll } from 'vitest'
import {
  render,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
  configure,
  getConfig
} from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import type { Memory } from '../hooks/useMemories'

// Both tests drive the page through several promise-driven re-renders (a dynamic
// import of the page, the mocked mutations resolving, then React commits) and
// assert with findBy/waitFor, which default to a 1000ms wall-clock ceiling. In
// isolation each step lands inside that, but under full-suite parallel load the
// CPU-starved worker can slip past 1000ms before a commit — flaking correct
// tests. Give the async utils headroom (the MutationObserver still resolves the
// instant the DOM updates, so passing tests aren't slowed); restored after the
// file so it can't bleed into suites sharing the worker.
// The test timeout is captured when `it()` registers, i.e. during collection of this
// module, so it must be raised here at module scope — inside beforeAll it is a no-op
// and each test keeps the 5000ms default, which fires before the asyncUtilTimeout
// below can report the DOM it was waiting on.
vi.setConfig({ testTimeout: 15000 })
let prevAsyncUtilTimeout = 1000
beforeAll(() => {
  prevAsyncUtilTimeout = getConfig().asyncUtilTimeout
  configure({ asyncUtilTimeout: 5000 })
})
afterAll(() => {
  configure({ asyncUtilTimeout: prevAsyncUtilTimeout })
  vi.resetConfig()
})

// Drive the Memories page's edit/delete handlers through the real UI. The data
// hook is mocked so we can assert exactly which backend mutations fire, and the
// brain-map hook returns an empty graph so the WebGL canvas (unavailable in
// jsdom) is never mounted.
const editMemory = vi.fn()
const deleteMemory = vi.fn()
const setMemoryVisibility = vi.fn()
const createMemory = vi.fn()
const refresh = vi.fn()
let memoriesList: Memory[] = []

vi.mock('../hooks/useMemories', () => ({
  useMemories: () => ({
    memories: memoriesList,
    loading: false,
    error: null,
    canonicalLifecycleExposed: false,
    createMemory,
    editMemory,
    setMemoryVisibility,
    deleteMemory,
    refresh
  })
}))

vi.mock('../hooks/useMemoryGraph', () => ({
  useMemoryGraph: () => ({
    graph: { nodes: [], edges: [] },
    centerNodeId: undefined,
    rebuild: vi.fn(),
    rebuilding: false
  })
}))

vi.mock('../lib/firebase', () => ({
  auth: { currentUser: { uid: 'A' } },
  onAuthStateChanged: () => () => {}
}))

const toast = vi.fn()
vi.mock('../lib/toast', () => ({ toast: (...args: unknown[]) => toast(...args) }))
// memoriesBulk (pulled in for manage mode) imports the axios client at module
// load; stub it so the import doesn't touch the network.
const apiGet = vi.fn()
const apiDelete = vi.fn()
vi.mock('../lib/apiClient', () => ({
  omiApi: {
    get: (...args: unknown[]) => apiGet(...args),
    post: vi.fn(),
    patch: vi.fn(),
    delete: (...args: unknown[]) => apiDelete(...args)
  }
}))

const mem = (id: string, content: string): Memory => ({
  id,
  uid: 'u',
  content,
  visibility: 'private',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z'
})

async function renderPage(strict = false): Promise<void> {
  const { Memories } = await import('./Memories')
  await (await import('../lib/authTeardown')).reconcileAccountForSignIn('A')
  const tree = (
    <MemoryRouter>
      <Memories />
    </MemoryRouter>
  )
  render(strict ? <StrictMode>{tree}</StrictMode> : tree)
}

beforeEach(() => {
  memoriesList = []
  editMemory.mockReset().mockResolvedValue(undefined)
  deleteMemory.mockReset().mockResolvedValue({ outcome: 'deleted' })
  setMemoryVisibility.mockReset().mockResolvedValue(undefined)
  createMemory.mockReset().mockResolvedValue(undefined)
  refresh.mockReset().mockResolvedValue(undefined)
})

afterEach(() => {
  cleanup()
  vi.resetModules()
})

describe('Memories — detail sheet stays in sync after an edit (FIX 1)', () => {
  it('shows the edited content in the open sheet instead of reverting to the stale prop', async () => {
    memoriesList = [mem('m1', 'Original content')]
    await renderPage()

    // Open the detail sheet, then enter edit mode.
    fireEvent.click(screen.getByText('Original content'))
    fireEvent.click(await screen.findByTitle('Click to edit'))

    const dialog = screen.getByRole('dialog')
    fireEvent.change(within(dialog).getByRole('textbox'), {
      target: { value: 'Updated content' }
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(editMemory).toHaveBeenCalledWith('m1', 'Updated content', expect.any(Function))
    )

    // The sheet reflects the edit. The background card still shows the old text
    // (the mocked list is unchanged), so 'Updated content' uniquely marks the
    // sheet. Before the fix, detailMemory stayed stale and this text never
    // appeared — the sheet kept rendering 'Original content'.
    const openSheet = screen.getByRole('dialog')
    await waitFor(() => expect(within(openSheet).getByText('Updated content')).toBeTruthy())
    expect(within(openSheet).queryByText('Original content')).toBeNull()
  })
})

describe('Memories — composer provenance', () => {
  it('creates a composed memory with the manual category', async () => {
    await renderPage()
    fireEvent.click(screen.getByText('New'))
    fireEvent.change(screen.getByPlaceholderText('Something Omi should remember about you…'), {
      target: { value: 'I prefer paper notes' }
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(createMemory).toHaveBeenCalledWith(
        'I prefer paper notes',
        { category: 'manual' },
        expect.any(Function)
      )
    )
  })
})

describe('Memories — a delete commits at most once (FIX 2)', () => {
  it('fires the backend delete exactly once when the pending delete is replaced under StrictMode', async () => {
    // StrictMode (on in main.tsx) double-invokes state updaters in dev. The old
    // code called commitDelete from INSIDE the setPendingDelete updater, so the
    // replacement path double-fired DELETE for the first memory (the second
    // hitting a 404 + spurious error toast). The commit now runs outside the
    // updater, and commitDelete is idempotent per id — so exactly one delete.
    memoriesList = [mem('a', 'Memory A'), mem('b', 'Memory B')]
    await renderPage(true)

    // Delete A → held in the undo window, nothing sent yet.
    fireEvent.click(screen.getByText('Memory A'))
    fireEvent.click(await screen.findByLabelText('Delete memory'))
    await screen.findByText('Memory deleted')
    expect(deleteMemory).not.toHaveBeenCalled()

    // Delete B → replaces the pending A, committing A's delete immediately.
    fireEvent.click(screen.getByText('Memory B'))
    fireEvent.click(await screen.findByLabelText('Delete memory'))

    await waitFor(() =>
      expect(deleteMemory).toHaveBeenCalledWith(memoriesList[0], expect.any(Function))
    )
    expect(deleteMemory.mock.calls.filter((c) => c[0].id === 'a')).toHaveLength(1)
  })
})

describe('Memories — a single delete that was not confirmed', () => {
  it.each([
    [{ outcome: 'changed' }, 'Memory not deleted', 'It had changed or was already gone.'],
    [
      { outcome: 'unclear', reason: 'Network Error' },
      'Could not confirm the deletion',
      'There was no clear answer. The memory may have been deleted.'
    ],
    [{ outcome: 'failed', reason: 'HTTP 400' }, 'Could not delete memory', 'HTTP 400'],
    [{ reason: 'offline' }, 'Could not delete memory', 'offline']
  ])('says so after %j and can be tried again', async (result, title, body) => {
    toast.mockReset()
    memoriesList = [mem('a', 'Memory A')]
    deleteMemory.mockResolvedValue(result)
    await renderPage()
    for (let n = 1; n <= 2; n++) {
      fireEvent.click(await screen.findByText('Memory A'))
      fireEvent.click(await screen.findByLabelText('Delete memory'))
      fireEvent.click(await screen.findByLabelText('Dismiss and delete now'))
      await waitFor(() => expect(toast).toHaveBeenCalledTimes(n))
      expect(toast).toHaveBeenLastCalledWith(title, expect.objectContaining({ body }))
    }
  })
})

describe('Memories — Delete selected', () => {
  const serve = (list: Memory[]): void => {
    apiGet.mockImplementation(async (_path: string, o?: { params?: { offset?: number } }) => ({
      data: o?.params?.offset ? [] : list
    }))
  }

  const selectAll = async (count: number): Promise<HTMLElement> => {
    await renderPage()
    fireEvent.click(screen.getByText('Select'))
    fireEvent.click(await screen.findByText(`Select all (${count})`))
    return screen.findByText(`Delete selected (${count})`)
  }

  beforeEach(() => {
    apiGet.mockReset()
    apiDelete.mockReset().mockResolvedValue({})
    toast.mockReset()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
  })

  const deletedPaths = (): unknown[] => apiDelete.mock.calls.map((c) => c[0])

  it('deletes only the ticked memories', async () => {
    serve([mem('a', 'Memory A'), mem('b', 'Memory B')])
    await renderPage()
    fireEvent.click(screen.getByText('Select'))
    fireEvent.click(await screen.findByText('Memory A'))
    fireEvent.click(await screen.findByText('Delete selected (1)'))
    await waitFor(() => expect(refresh).toHaveBeenCalled())
    expect(deletedPaths()).toEqual(['/v3/memories/a'])
    expect(screen.getByText('Memory B')).toBeTruthy()
  })

  it('deletes nothing when the confirmation is declined', async () => {
    serve([mem('a', 'Memory A')])
    const button = await selectAll(1)
    apiGet.mockClear()
    vi.mocked(window.confirm).mockReturnValue(false)
    fireEvent.click(button)
    await new Promise((r) => setTimeout(r, 50))
    expect(window.confirm).toHaveBeenCalledTimes(1)
    expect(apiGet).not.toHaveBeenCalled()
    expect(apiDelete).not.toHaveBeenCalled()
  })

  it('says before the run what is checked, what can be missed and what Stop does', async () => {
    serve([mem('a', 'Memory A')])
    vi.mocked(window.confirm).mockReturnValue(false)
    fireEvent.click(await selectAll(1))
    expect(window.confirm).toHaveBeenCalledWith(
      'Delete 1 selected memory? We check each memory again and skip it if its text differs from what you selected. Edits after that check can still be deleted. Stop or leave this page to prevent further delete requests for this selection. A request already sent may finish. If you only close the window, deleting goes on in the background. This cannot be undone.'
    )
  })

  it('locks every button but Stop while it runs, and starts anew after a Stop', async () => {
    serve([mem('a', 'Memory A'), mem('b', 'Memory B')])
    const button = await selectAll(2)
    let answer = (): void => {}
    apiDelete.mockImplementationOnce(() => new Promise<void>((r) => (answer = r)))
    const off = (text: string): boolean | undefined =>
      screen.getByText(text).closest('button')?.disabled
    expect(['Done', 'Select all (2)', 'Clear', 'Delete selected (2)'].map(off)).toEqual([
      false,
      false,
      false,
      false
    ])
    fireEvent.click(button)
    await waitFor(() => expect(apiDelete).toHaveBeenCalledTimes(1))
    expect(['Done', 'Select all (2)', 'Clear', 'Delete selected (2)', 'Stop'].map(off)).toEqual([
      true,
      true,
      true,
      true,
      false
    ])
    fireEvent.click(screen.getByText('Stop'))
    answer()
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1))
    fireEvent.click(await screen.findByText('Delete selected (1)'))
    await waitFor(() => expect(deletedPaths()).toEqual(['/v3/memories/a', '/v3/memories/b']))
    await waitFor(() => expect(off('Delete selected (0)')).toBe(true))
  })

  it('keeps a failed memory in the list and ticked', async () => {
    serve([mem('a', 'Memory A')])
    const button = await selectAll(1)
    apiDelete.mockRejectedValue({ response: { status: 400 } })
    fireEvent.click(button)
    await waitFor(() => expect(refresh).toHaveBeenCalled())
    expect(screen.getByText('Memory A')).toBeTruthy()
    expect(screen.getByText('Delete selected (1)')).toBeTruthy()
  })

  it('does not say that nothing was deleted when an answer got lost', async () => {
    serve([mem('a', 'Memory A'), mem('b', 'Memory B')])
    const button = await selectAll(2)
    apiDelete.mockImplementation(async () => {
      apiGet.mockReset().mockRejectedValue(new Error('offline'))
      throw new Error('Network Error')
    })
    fireEvent.click(button)
    await waitFor(() => expect(toast).toHaveBeenCalled(), { timeout: 5000 })
    expect(toast).toHaveBeenCalledWith(
      'No deletion was confirmed',
      expect.objectContaining({
        tone: 'warn',
        body: '1 may have been deleted, there was no clear answer. 1 not tried. Reason: Network Error'
      })
    )
    expect(screen.getByText('Memory A')).toBeTruthy()
  })

  it('says so when the list cannot be reloaded afterwards', async () => {
    serve([mem('a', 'Memory A')])
    const button = await selectAll(1)
    refresh.mockRejectedValue(new Error('offline'))
    fireEvent.click(button)
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith('Could not reload your memories', {
        tone: 'error',
        body: 'offline'
      })
    )
  })

  it('locks the ticks while it runs', async () => {
    serve([mem('a', 'Memory A'), mem('b', 'Memory B')])
    const button = await selectAll(2)
    let answer = (): void => {}
    apiDelete.mockImplementationOnce(() => new Promise<void>((r) => (answer = r)))
    fireEvent.click(button)
    await waitFor(() => expect(apiDelete).toHaveBeenCalled())
    const boxes = screen.getAllByRole<HTMLInputElement>('checkbox')
    expect(boxes.map((b) => b.disabled)).toEqual([true, true])
    fireEvent.click(screen.getByText('Memory B'))
    expect(screen.getByText('Delete selected (2)')).toBeTruthy()
    fireEvent.click(screen.getByText('Stop'))
    answer()
    await waitFor(() => expect(refresh).toHaveBeenCalled())
    expect(deletedPaths()).toEqual(['/v3/memories/a'])
    expect(toast).toHaveBeenCalledWith(
      'Deleted 1 of 2',
      expect.objectContaining({ body: '1 not tried, you stopped.' })
    )
    fireEvent.click(screen.getByText('Memory B'))
    expect(await screen.findByText('Delete selected (0)')).toBeTruthy()
  })

  it('ends the run when the page goes away during a rate-limit pause', async () => {
    serve([mem('a', 'Memory A'), mem('b', 'Memory B')])
    const button = await selectAll(2)
    apiDelete.mockRejectedValueOnce({ response: { status: 429, headers: { 'retry-after': '1' } } })
    fireEvent.click(button)
    await waitFor(() => expect(apiDelete).toHaveBeenCalledTimes(1))
    apiGet.mockClear()
    cleanup() // signing out or opening a conversation removes the page
    await waitFor(() => expect(toast).toHaveBeenCalled())
    await new Promise((r) => setTimeout(r, 1500))
    expect(apiGet).not.toHaveBeenCalled()
    expect(apiDelete).toHaveBeenCalledTimes(1)
    expect(toast).toHaveBeenCalledWith(
      'Nothing was deleted',
      expect.objectContaining({ body: '2 not tried, you left the page.' })
    )
  })

  it('names both the failed and the changed ones', async () => {
    serve([mem('a', 'Memory A'), mem('b', 'Memory B')])
    const button = await selectAll(2)
    apiDelete.mockImplementation(async () => {
      serve([mem('a', 'Memory A'), mem('b', 'New text')])
      throw { response: { status: 400 } }
    })
    fireEvent.click(button)
    await waitFor(() => expect(refresh).toHaveBeenCalled())
    expect(toast).toHaveBeenCalledWith(
      'Nothing was deleted',
      expect.objectContaining({
        tone: 'warn',
        body: '1 failed. 1 had changed or were already gone. Reason: HTTP 400'
      })
    )
  })

  it('leaves a memory alone that was rewritten elsewhere since the list was opened', async () => {
    serve([mem('a', 'Old text'), mem('b', 'Memory B')])
    const button = await selectAll(2)
    serve([mem('a', 'New text from the phone'), mem('b', 'Memory B')])
    fireEvent.click(button)
    await waitFor(() => expect(refresh).toHaveBeenCalled())
    expect(deletedPaths()).toEqual(['/v3/memories/b'])
    expect(screen.getByText('New text from the phone')).toBeTruthy()
    expect(screen.getByText('Delete selected (0)')).toBeTruthy()
  })

  it('deletes nothing when the list cannot be loaded again', async () => {
    serve([mem('a', 'Memory A')])
    const button = await selectAll(1)
    apiGet.mockReset().mockRejectedValue(new Error('offline'))
    fireEvent.click(button)
    await waitFor(() => expect(apiGet).toHaveBeenCalled())
    await waitFor(() => expect(button.closest('button')?.disabled).toBe(false))
    expect(apiDelete).not.toHaveBeenCalled()
  })
})
