// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

const { auth, listeners } = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  listeners: new Set<(user: unknown) => void>()
}))
vi.mock('../lib/firebase', () => ({
  auth,
  onAuthStateChanged: (_: unknown, fn: (user: unknown) => void) => {
    listeners.add(fn)
    return () => listeners.delete(fn)
  }
}))
const get = vi.fn()
vi.mock('../lib/apiClient', () => ({ omiApi: { get: (...a: unknown[]) => get(...a) } }))
vi.mock('../lib/toast', () => ({ toast: vi.fn() }))

import { Tasks } from './Tasks'
import { reconcileAccountForSignIn, teardownUserData } from '../lib/authTeardown'
import { cache } from '../lib/tasksCache'

const row = (description: string): object => ({
  id: 1,
  backendId: 'b1',
  backendSynced: true,
  description,
  completed: false,
  tags: [],
  dueAt: null,
  createdAt: 1_000,
  updatedAt: 1_000
})
const never = (): Promise<never> => new Promise(() => {})
const announce = (): void => listeners.forEach((fn) => fn(auth.currentUser))
async function nextSession(uid: string): Promise<void> {
  await teardownUserData(auth.currentUser?.uid ?? null, 'sign-out')
  auth.currentUser = { uid }
  await reconcileAccountForSignIn(uid)
  announce()
}
const open = vi.fn()
const omi = {
  tasksReconcile: vi.fn(async () => {}),
  tasksListIncomplete: open,
  tasksListCompleted: async () => [],
  tasksCreate: vi.fn(async () => {}),
  tasksToggle: vi.fn(async () => {}),
  tasksUpdate: vi.fn(async () => {}),
  tasksDelete: vi.fn(async () => {}),
  onTasksChanged: () => () => {},
  onTasksOpFailed: () => () => {}
}
const show = (): ReturnType<typeof render> =>
  render(
    <MemoryRouter initialEntries={['/tasks']}>
      <Tasks />
    </MemoryRouter>
  )

beforeEach(async () => {
  localStorage.clear()
  ;(window as unknown as { omi: unknown }).omi = omi
  Element.prototype.scrollIntoView = vi.fn()
  vi.clearAllMocks()
  open.mockReset().mockImplementation(never)
  get.mockReset().mockResolvedValue({ data: [] })
  await nextSession('one')
})
afterEach(cleanup)

describe('Tasks and the session', () => {
  it('starts empty in a new session', async () => {
    open.mockResolvedValue([row('first list')])
    const first = show()
    await screen.findByText('first list')
    first.unmount()
    await nextSession('two')
    open.mockImplementation(never)
    show()
    expect(screen.queryByText('first list')).toBeNull()
  })

  it('does not keep a read that ends after its session', async () => {
    let answer = (_: unknown): void => {}
    open.mockReturnValue(new Promise((r) => (answer = r)))
    const first = show()
    await waitFor(() => expect(open).toHaveBeenCalled())
    first.unmount()
    await nextSession('two')
    await act(async () => answer([row('late list')]))
    open.mockImplementation(never)
    show()
    expect(screen.queryByText('late list')).toBeNull()
  })

  it('shows nothing cached while the session is still being set up', () => {
    cache.items = [row('cached list')] as never
    auth.currentUser = { uid: 'two' }
    show()
    expect(screen.queryByText('cached list')).toBeNull()
    expect(open).not.toHaveBeenCalled()
  })

  it('clears the list when the session ends, before anything new is read', async () => {
    open.mockResolvedValue([row('first list')])
    show()
    await screen.findByText('first list')
    auth.currentUser = null
    open.mockImplementation(never)
    act(announce)
    expect(screen.queryByText('first list')).toBeNull()
    expect(cache.items).toBeNull()
  })

  it('reads nothing while nobody is signed in', async () => {
    open.mockResolvedValue([row('first list')])
    show()
    await screen.findByText('first list')
    open.mockClear()
    auth.currentUser = null
    await act(async () => announce())
    expect(open).not.toHaveBeenCalled()
    expect(cache.items).toBeNull()
    expect(screen.queryByText('first list')).toBeNull()
  })

  it('reads the list once this device is ready, when it opened before that', async () => {
    open.mockResolvedValue([row('first list')])
    auth.currentUser = { uid: 'two' }
    show()
    await act(async () => {})
    expect(open).not.toHaveBeenCalled()
    await act(() => reconcileAccountForSignIn('two'))
    expect(await screen.findByText('first list')).not.toBeNull()
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1))
  })

  it('reads nothing more after it was closed', async () => {
    const page = show()
    await waitFor(() => expect(open).toHaveBeenCalled())
    page.unmount()
    open.mockClear()
    await act(() => nextSession('two'))
    expect(open).not.toHaveBeenCalled()
  })

  it('refreshes only within its session, and can do so again in the next one', async () => {
    open.mockResolvedValue([row('first list')])
    show()
    await screen.findByText('first list')
    const refresh = (): boolean => fireEvent.click(screen.getByTitle('Refresh'))
    auth.currentUser = { uid: 'two' } // not announced yet
    refresh()
    expect(omi.tasksReconcile).not.toHaveBeenCalled()
    auth.currentUser = { uid: 'one' }
    omi.tasksReconcile.mockReturnValueOnce(never())
    refresh()
    expect(omi.tasksReconcile).toHaveBeenCalledTimes(1)
    await act(() => nextSession('two'))
    await act(async () => void refresh())
    expect(omi.tasksReconcile).toHaveBeenCalledTimes(2)
  })

  it('keeps no titles that arrive after their session', async () => {
    let answer = (_: unknown): void => {}
    get.mockReturnValue(new Promise((r) => (answer = r)))
    show()
    await waitFor(() => expect(get).toHaveBeenCalled())
    auth.currentUser = { uid: 'two' }
    await act(async () => answer({ data: [{ id: 'c1', structured: { title: 'Title' } }] }))
    expect(cache.convs).toEqual({})
  })

  it('asks for the conversation titles again in a new session', async () => {
    open.mockResolvedValue([row('first list')])
    get.mockResolvedValue({ data: [{ id: 'c1', structured: { title: 'Title' } }] })
    const first = show()
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1))
    await act(async () => {})
    first.unmount()
    await nextSession('two')
    show()
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2))
  })

  it('empties the list in place and reads it again when the session changes', async () => {
    open.mockResolvedValue([row('first list')])
    show()
    await screen.findByText('first list')
    open.mockResolvedValue([row('second list')])
    await act(() => nextSession('two'))
    expect(await screen.findByText('second list')).not.toBeNull()
    expect(screen.queryByText('first list')).toBeNull()
  })

  it('changes no row and saves no draft of an ended session', async () => {
    open.mockResolvedValue([row('first list')])
    show()
    await screen.findByText('first list')
    fireEvent.click(screen.getByTitle('Add a task'))
    const draft = screen.getByPlaceholderText('What needs to get done?')
    fireEvent.change(draft, { target: { value: 'a draft' } })
    auth.currentUser = { uid: 'two' } // not announced yet
    fireEvent.click(screen.getByLabelText('Delete task'))
    fireEvent.click(screen.getByLabelText('Mark as done'))
    fireEvent.keyDown(draft, { key: 'Enter' })
    fireEvent.click(screen.getByText('first list'))
    const edit = screen.getByDisplayValue('first list')
    fireEvent.change(edit, { target: { value: 'changed' } })
    fireEvent.blur(edit)
    await act(async () => {})
    expect(omi.tasksToggle).not.toHaveBeenCalled()
    expect(omi.tasksUpdate).not.toHaveBeenCalled()
    expect(omi.tasksDelete).not.toHaveBeenCalled()
    expect(omi.tasksCreate).not.toHaveBeenCalled()
    act(announce)
    expect(screen.queryByPlaceholderText('What needs to get done?')).toBeNull()
  })
})
