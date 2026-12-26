// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useNavigate } from 'react-router-dom'
import type { Memory } from '../hooks/useMemories'

// "Delete selected" inside the real panel router, where another tab only hides this page.
const h = vi.hoisted(() => ({
  auth: { currentUser: { uid: 'A' } as { uid: string } | null },
  get: vi.fn(),
  delete: vi.fn(),
  toast: vi.fn(),
  refresh: vi.fn()
}))
vi.mock('../lib/firebase', () => ({ auth: h.auth, onAuthStateChanged: () => () => {} }))
vi.mock('../lib/apiClient', () => ({ omiApi: { get: h.get, delete: h.delete } }))
vi.mock('../lib/toast', () => ({ toast: h.toast }))
vi.mock('../hooks/useMemories', () => ({
  useMemories: () => ({ memories: [], loading: false, error: null, refresh: h.refresh })
}))
vi.mock('../hooks/useMemoryGraph', () => ({
  useMemoryGraph: () => ({ graph: { nodes: [], edges: [] }, rebuild: vi.fn(), rebuilding: false })
}))
function stub(name: string) {
  return function Page(): React.JSX.Element {
    return <div data-page={name} />
  }
}
vi.mock('./Home', () => ({ Home: stub('home') }))
vi.mock('./Conversations', () => ({ Conversations: stub('conversations') }))
vi.mock('./Settings', () => ({ Settings: stub('settings') }))
vi.mock('./Tasks', () => ({ Tasks: stub('tasks') }))
vi.mock('./Goals', () => ({ Goals: stub('goals') }))
vi.mock('./Apps', () => ({ Apps: stub('apps') }))
vi.mock('./Rewind', () => ({ Rewind: stub('rewind') }))
vi.mock('./LiveConversation', () => ({ LiveConversation: stub('live') }))
vi.mock('./ConversationDetail', () => ({ ConversationDetail: stub('detail') }))

import { MainViews } from '../components/layout/MainViews'
import { reconcileAccountForSignIn } from '../lib/authTeardown'

function Harness(): React.JSX.Element {
  const navigate = useNavigate()
  return (
    <>
      <button onClick={() => navigate('/tasks')}>to tasks</button>
      <button onClick={() => navigate('/memories')}>to memories</button>
      <MainViews />
    </>
  )
}

const mem = (id: string): Memory => ({ id, uid: 'u', content: `Memory ${id}` }) as Memory
const pause = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms))

/** Starts a run over both memories; the server asks the first delete to wait a second. */
async function startPausedRun(): Promise<void> {
  render(
    <MemoryRouter initialEntries={['/memories']}>
      <Harness />
    </MemoryRouter>
  )
  // The other tabs mount after 1.8 s; from then on this page is hidden, not unmounted.
  const tasks = (): Element | null => document.querySelector('[data-page="tasks"]')
  await waitFor(() => expect(tasks()).toBeTruthy(), { timeout: 5000 })
  fireEvent.click(screen.getByText('Select'))
  fireEvent.click(await screen.findByText('Select all (2)'))
  h.delete.mockRejectedValueOnce({ response: { status: 429, headers: { 'retry-after': '1' } } })
  fireEvent.click(await screen.findByText('Delete selected (2)'))
  await waitFor(() => expect(h.delete).toHaveBeenCalledTimes(1))
}

describe('Memories — leaving the tab during Delete selected', () => {
  vi.setConfig({ testTimeout: 15_000 })

  beforeEach(async () => {
    h.auth.currentUser = { uid: 'A' }
    await reconcileAccountForSignIn('A')
    h.get.mockReset().mockImplementation(async (_path, o?: { params?: { offset?: number } }) => ({
      data: o?.params?.offset ? [] : [mem('a'), mem('b')]
    }))
    h.delete.mockReset().mockResolvedValue({})
    h.toast.mockReset()
    h.refresh.mockReset().mockResolvedValue(undefined)
    vi.spyOn(window, 'confirm').mockReturnValue(true)
  })
  afterEach(cleanup)

  it('ends the run, also when the person is back before the pause is over', async () => {
    await startPausedRun()
    fireEvent.click(screen.getByText('to tasks'))
    expect(screen.getByText('Stop').closest('div.hidden')).toBeTruthy()
    fireEvent.click(screen.getByText('to memories'))
    await pause(1500)
    expect(h.delete).toHaveBeenCalledTimes(1)
    expect(h.toast).toHaveBeenCalledWith(
      'Nothing was deleted',
      expect.objectContaining({ body: '2 not tried, you left the page.' })
    )

    // A new confirmed run is not held back by the earlier one.
    fireEvent.click(await screen.findByText('Delete selected (2)'))
    await waitFor(() => expect(h.delete).toHaveBeenCalledTimes(3), { timeout: 5000 })
  })

  it.each([null, { uid: 'B' }])('ends the run when the account becomes %j', async (user) => {
    await startPausedRun()
    h.auth.currentUser = user
    await pause(1500)
    expect(h.delete).toHaveBeenCalledTimes(1)
    expect(h.toast).toHaveBeenCalledWith(
      'Nothing was deleted',
      expect.objectContaining({ body: '2 not tried, the account was signed out or changed.' })
    )
    expect(h.refresh).not.toHaveBeenCalled()
  })
})
