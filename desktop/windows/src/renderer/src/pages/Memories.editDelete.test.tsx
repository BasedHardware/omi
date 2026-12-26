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
  deleteMemory.mockReset().mockResolvedValue(undefined)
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

    await waitFor(() => expect(editMemory).toHaveBeenCalledWith('m1', 'Updated content'))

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
      expect(createMemory).toHaveBeenCalledWith('I prefer paper notes', { category: 'manual' })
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

    await waitFor(() => expect(deleteMemory).toHaveBeenCalledWith('a'))
    expect(deleteMemory.mock.calls.filter((c) => c[0] === 'a')).toHaveLength(1)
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
