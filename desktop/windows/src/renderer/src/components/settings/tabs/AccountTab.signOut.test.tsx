// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { LocalConversation } from '../../../../../shared/types'

const h = vi.hoisted(() => ({
  enabled: true,
  track: vi.fn(),
  signOutUser: vi.fn(async () => {}),
  post: vi.fn(),
  get: vi.fn(async () => ({ data: [] }))
}))
vi.mock('../../../lib/firebase', () => ({
  auth: { currentUser: { uid: 'a', email: 'person@example.com' } },
  signOutUser: h.signOutUser
}))
vi.mock('../../../lib/apiClient', () => ({ omiApi: { post: h.post, get: h.get } }))
vi.mock('../../../lib/userProfile', () => ({ setDisplayName: vi.fn(async () => {}) }))
vi.mock('../../../lib/recordingRecovery', () => ({
  recordingRecoveryEnabled: () => h.enabled,
  trackRecordingRecovery: h.track
}))

import { AccountTab } from './AccountTab'
import { SettingsSearchProvider } from '../SettingsSearchProvider'
import { SIGN_OUT_UPLOAD_LIMIT_MS } from '../../../lib/signOut'

const pending: LocalConversation = {
  id: 'local-1',
  startedAt: 0,
  endedAt: 60_000,
  transcript: 'You: hi',
  createdAt: 1,
  syncState: 'pending',
  segments: [{ text: 'hi', is_user: true, start: 0, end: 1 }]
}

let rows: Map<string, LocalConversation>
const listLocalConversations = vi.fn(async () => [...rows.values()])

beforeEach(() => {
  vi.useFakeTimers()
  h.enabled = true
  h.track.mockClear()
  h.signOutUser.mockClear()
  h.post.mockReset().mockResolvedValue({ data: { id: 'cloud-1' } })
  listLocalConversations.mockClear()
  rows = new Map([[pending.id, pending]])
  ;(window as unknown as { omi: unknown }).omi = {
    listLocalConversations,
    getLocalConversation: async (id: string) => rows.get(id) ?? null,
    updateLocalConversationSync: async (id: string, patch: Partial<LocalConversation>) => {
      rows.set(id, { ...rows.get(id)!, ...patch })
    },
    claimConversationForPosting: async (id: string) => {
      rows.set(id, { ...rows.get(id)!, syncState: 'posting' })
      return true
    }
  }
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

const button = (name: string): HTMLElement => screen.getByRole('button', { name })
async function clickSignOut(waitMs = 0): Promise<void> {
  render(
    <SettingsSearchProvider>
      <AccountTab />
    </SettingsSearchProvider>
  )
  fireEvent.click(button('Sign out'))
  await act(() => vi.advanceTimersByTimeAsync(waitMs))
}

describe('sign out with pending recordings', () => {
  it('uploads the pending row, then signs out without asking', async () => {
    await clickSignOut()
    expect(h.post).toHaveBeenCalledOnce()
    expect(rows.get('local-1')!.syncState).toBe('done')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(h.signOutUser).toHaveBeenCalledOnce()
    expect(h.track.mock.calls[0][0]).toMatchObject({ reason: 'sign_out', outcome: 'recovered' })
  })

  it('asks when the row cannot upload; keeping is the default and deletes nothing', async () => {
    h.post.mockRejectedValue({ isAxiosError: true, response: { status: 500 } })
    await clickSignOut()
    expect(screen.getByRole('dialog').textContent).toContain(
      '1 recording on this computer hasn’t been uploaded to Omi. Signing out deletes it for good.'
    )
    expect(document.activeElement).toBe(button('Keep me signed in'))
    fireEvent.click(button('Keep me signed in'))
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(h.signOutUser).not.toHaveBeenCalled()
    expect(rows.size).toBe(1)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(button('Sign out')).toBeTruthy()
    expect(h.track.mock.calls[0]).toMatchObject([{ outcome: 'degraded' }, { left: 1 }])
  })

  it('Escape keeps the user signed in', async () => {
    h.post.mockRejectedValue({ isAxiosError: true, response: { status: 500 } })
    await clickSignOut()
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(h.signOutUser).not.toHaveBeenCalled()
  })

  it('signs out after "Sign out and delete"', async () => {
    h.post.mockRejectedValue({ isAxiosError: true, response: { status: 500 } })
    await clickSignOut()
    fireEvent.click(button('Sign out and delete'))
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(h.signOutUser).toHaveBeenCalledOnce()
  })

  it('stops waiting for a stalled upload at the limit, then asks', async () => {
    let finish = (): void => {}
    h.post.mockReturnValue(
      new Promise((resolve) => {
        finish = () => resolve({ data: { id: 'cloud-1' } })
      })
    )
    await clickSignOut(SIGN_OUT_UPLOAD_LIMIT_MS - 1)
    expect(screen.queryByRole('dialog')).toBeNull()
    await act(() => vi.advanceTimersByTimeAsync(1))
    expect(screen.getByRole('dialog')).toBeTruthy()
    expect(h.signOutUser).not.toHaveBeenCalled()
    await act(async () => finish()) // leave no upload in flight for the next test
  })

  it('cancels the upload before asking, so a deleted recording cannot reach the cloud', async () => {
    h.post.mockReturnValue(new Promise(() => {}))
    rows = new Map([['slow', { ...pending, id: 'slow' }]])
    await clickSignOut(SIGN_OUT_UPLOAD_LIMIT_MS)
    expect(screen.getByRole('dialog')).toBeTruthy()
    expect(h.post.mock.calls[0][2].signal.aborted).toBe(true)
  })

  it('asks about a local-only recording without uploading it', async () => {
    rows = new Map([['m', { ...pending, id: 'm', syncState: 'local_only', segments: undefined }]])
    await clickSignOut()
    expect(h.post).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toBeTruthy()
  })

  it('asks when the recordings cannot be read', async () => {
    listLocalConversations.mockRejectedValue(new Error('db'))
    await clickSignOut()
    expect(screen.getByRole('dialog').textContent).toContain('may have recordings')
    listLocalConversations.mockImplementation(async () => [...rows.values()])
  })

  it('ignores saved recordings and chats', async () => {
    rows = new Map([
      ['a', { ...pending, id: 'a', syncState: 'done' }],
      ['b', { ...pending, id: 'b', kind: 'chat', syncState: 'local_only', segments: undefined }]
    ])
    await clickSignOut()
    expect(h.signOutUser).toHaveBeenCalledOnce()
    expect(h.track).not.toHaveBeenCalled()
  })

  it('switch off: signs out at once, as before', async () => {
    h.enabled = false
    await clickSignOut()
    expect(h.post).not.toHaveBeenCalled()
    expect(h.signOutUser).toHaveBeenCalledOnce()
  })
})
