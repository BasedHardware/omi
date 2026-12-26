// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const { toast } = vi.hoisted(() => ({ toast: vi.fn() }))
vi.mock('../../../../lib/toast', () => ({ toast }))
vi.mock('../../../../lib/xSession', () => ({
  getXSession: async () => ({ apiBase: '', token: 't' })
}))
vi.mock('../../../../hooks/useMemories', () => ({ useMemories: () => ({ refresh: vi.fn() }) }))

import { XConnector } from './XConnector'

const none = { connected: false, postCount: 0, memoryCount: 0, syncing: false }
const connected = { ...none, connected: true, handle: 'ada', postCount: 2, memoryCount: 1 }
const omi = { xStatus: vi.fn(), xFindAccount: vi.fn(), xSync: vi.fn(), xDisconnect: vi.fn() }

beforeEach(() => {
  toast.mockReset()
  Object.values(omi).forEach((f) => f.mockReset())
  omi.xStatus.mockResolvedValue(none)
  omi.xFindAccount.mockResolvedValue({ handle: 'ada', name: 'Ada L', bio: 'Engines' })
  ;(window as unknown as { omi: unknown }).omi = omi
})
afterEach(cleanup)

const findAccount = async (typed: string): Promise<void> => {
  render(<XConnector />)
  fireEvent.change(screen.getByLabelText('Your X name'), { target: { value: typed } })
  fireEvent.click(screen.getByText('Find account'))
}

describe('XConnector', () => {
  it('imports only after the person confirms the account that was found', async () => {
    omi.xSync.mockResolvedValue({ success: true, newPosts: 2, memoriesCreated: 1 })
    await findAccount('@ada')

    await screen.findByText('Ada L · @ada')
    expect(omi.xSync).not.toHaveBeenCalled()

    omi.xStatus.mockResolvedValue(connected)
    fireEvent.click(screen.getByText('Import public posts'))
    await screen.findByText('Public posts from @ada · 2 posts, 1 memory')
    expect(omi.xSync).toHaveBeenCalledWith(expect.anything(), 'ada')
    expect(toast).toHaveBeenCalledWith('Imported 2 public posts from @ada', { tone: 'success' })
  })

  it('says so, and offers no import, when nobody has that name or the lookup fails', async () => {
    omi.xFindAccount.mockResolvedValueOnce(null)
    await findAccount('nobody')
    await screen.findByText('There is no X account named @nobody.')

    omi.xFindAccount.mockRejectedValueOnce(new Error('HTTP 500'))
    fireEvent.click(screen.getByText('Find account'))
    await screen.findByText(/Couldn't look up @nobody/)
    expect(screen.queryByText('Import public posts')).toBeNull()
  })

  it('never reports success when nothing came in', async () => {
    omi.xSync.mockResolvedValueOnce({ success: false, newPosts: 0, error: 'no_public_posts' })
    await findAccount('ada')
    fireEvent.click(await screen.findByText('Import public posts'))
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith('Nothing imported from @ada', {
        tone: 'error',
        body: expect.stringContaining('no public posts Omi can read')
      })
    )

    omi.xSync.mockResolvedValueOnce({ success: true, newPosts: 0, memoriesCreated: 0 })
    fireEvent.click(screen.getByText('Import public posts'))
    await waitFor(() => expect(toast).toHaveBeenCalledWith('No new public posts from @ada'))
    expect(toast).not.toHaveBeenCalledWith(expect.anything(), { tone: 'success' })
  })

  it('reads the saved account again without asking for its name', async () => {
    omi.xStatus.mockResolvedValue(connected)
    omi.xSync.mockResolvedValue({ success: false, newPosts: 0, error: 'fetch_failed' })
    render(<XConnector />)
    fireEvent.click(await screen.findByText('Sync now'))
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        'Nothing imported from @ada',
        expect.objectContaining({ tone: 'error' })
      )
    )
    expect(omi.xSync).toHaveBeenCalledWith(expect.anything(), undefined)
  })
})
