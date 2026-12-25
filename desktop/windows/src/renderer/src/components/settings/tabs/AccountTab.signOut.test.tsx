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
import {
  __resetRetryThrottle,
  retryUnsyncedConversations
} from '../../../lib/sync/conversationSync'
import * as gate from '../../../../../main/ipc/uploadGate'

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
  __resetRetryThrottle()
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
    },
    beginUpload: async () => gate.beginUpload(),
    mayUpload: async (ticket: number | null) => gate.mayUpload(ticket),
    endUpload: async () => gate.endUpload(),
    pauseUploads: () => gate.pauseUploads(),
    resumeUploads: async () => gate.resumeUploads()
  }
})
afterEach(() => {
  cleanup()
  gate.resumeUploads()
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
    expect(h.signOutUser.mock.calls).toEqual([[false]])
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
    // Only recordings the user agreed to delete are not kept for them.
    expect(h.signOutUser.mock.calls).toEqual([[true]])
  })

  // A post that stays open until the returned function answers it.
  function holdPost(): () => void {
    let finish = (): void => {}
    h.post.mockImplementationOnce(
      () => new Promise((resolve) => (finish = () => resolve({ data: { id: 'cloud-1' } })))
    )
    return () => finish()
  }

  it('a slow upload that lands after 10s is counted as saved, without asking', async () => {
    const finish = holdPost()
    await clickSignOut(SIGN_OUT_UPLOAD_LIMIT_MS + 1_000)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(h.signOutUser).not.toHaveBeenCalled()
    await act(async () => {
      finish()
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(rows.get('local-1')!.syncState).toBe('done')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(h.signOutUser).toHaveBeenCalledOnce()
  })

  it('stops waiting for a stalled upload at the cap, then asks', async () => {
    const finish = holdPost()
    await clickSignOut(SIGN_OUT_UPLOAD_LIMIT_MS + gate.SETTLE_LIMIT_MS - 1)
    expect(screen.queryByRole('dialog')).toBeNull()
    await act(() => vi.advanceTimersByTimeAsync(1))
    expect(screen.getByRole('dialog')).toBeTruthy()
    expect(h.signOutUser).not.toHaveBeenCalled()
    await act(async () => {
      finish() // leave no upload in flight for the next test
      await vi.advanceTimersByTimeAsync(0)
    })
  })

  it('a retry while the dialog is open sends nothing; staying signed in resumes uploads', async () => {
    h.post.mockRejectedValueOnce({ isAxiosError: true, response: { status: 500 } })
    await clickSignOut()
    expect(screen.getByRole('dialog')).toBeTruthy()
    await retryUnsyncedConversations([...rows.values()])
    expect(h.post).toHaveBeenCalledOnce()
    fireEvent.click(button('Keep me signed in'))
    await act(() => vi.advanceTimersByTimeAsync(0))
    __resetRetryThrottle()
    await retryUnsyncedConversations([...rows.values()])
    expect(h.post).toHaveBeenCalledTimes(2)
    expect(rows.get('local-1')!.syncState).toBe('done')
  })

  it('sends nothing during the wipe, and resumes uploads when sign-out fails', async () => {
    h.post.mockRejectedValueOnce({ isAxiosError: true, response: { status: 500 } })
    h.signOutUser.mockImplementationOnce(async () => {
      await retryUnsyncedConversations([...rows.values()])
      throw new Error('offline')
    })
    await clickSignOut()
    fireEvent.click(button('Sign out and delete'))
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(h.signOutUser).toHaveBeenCalledOnce()
    expect(h.post).toHaveBeenCalledOnce()
    __resetRetryThrottle()
    await retryUnsyncedConversations([...rows.values()])
    expect(rows.get('local-1')!.syncState).toBe('done')
  })

  it('asks again when another recording was saved while the dialog was open', async () => {
    h.post.mockRejectedValue({ isAxiosError: true, response: { status: 500 } })
    await clickSignOut()
    rows.set('local-2', { ...pending, id: 'local-2' })
    fireEvent.click(button('Sign out and delete'))
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(h.signOutUser).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog').textContent).toContain('2 recordings on this computer')
    fireEvent.click(button('Sign out and delete'))
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(h.signOutUser).toHaveBeenCalledOnce()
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
