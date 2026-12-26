// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  sync: vi.fn(async (_: { id: string }) => ({ status: 'done' }))
}))
vi.mock('../firebase', () => ({ auth: h.auth }))
vi.mock('./conversationSync', () => ({ syncLocalConversation: h.sync }))

import {
  getLocalDataId,
  handLocalDataTo,
  startNewLocalData,
  takesRecording
} from '../../../../main/rewind/rewindAccount'
import type { LocalConversation } from '../../../../shared/types'
import { BACKFILL_PACE_MS, runBackfill, type BackfillProgress } from './backfill'
import { POST_HISTORY_KEY } from './backfillStorageKey'

const rows = ['one', 'two', 'three'].map(
  (id) => ({ id, startedAt: 0, endedAt: 60_000, transcript: 'You: hello' }) as LocalConversation
)
const saved: string[] = []
// The real rule of the main process.
const insertLocalConversation = vi.fn(async (c: LocalConversation, id: number, owner: string) => {
  const taken = takesRecording(id, owner)
  if (taken) saved.push(c.id)
  return taken
})
const nextSession = (): void => {
  h.auth.currentUser = { uid: 'b' }
  startNewLocalData()
  handLocalDataTo('b')
}
const posts = (): unknown[] => JSON.parse(localStorage.getItem(POST_HISTORY_KEY) ?? '[]')

/** `after` runs once the first row is through. */
async function run(after = (): void => {}): Promise<BackfillProgress> {
  const running = runBackfill(rows)
  await vi.advanceTimersByTimeAsync(BACKFILL_PACE_MS / 2)
  after()
  await vi.advanceTimersByTimeAsync(BACKFILL_PACE_MS * 5)
  return running
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  localStorage.clear()
  saved.length = 0
  h.auth.currentUser = { uid: 'a' }
  startNewLocalData()
  handLocalDataTo('a')
  ;(window as unknown as { omi: unknown }).omi = {
    insertLocalConversation,
    localDataId: async () => getLocalDataId()
  }
})
afterEach(() => vi.useRealTimers())

describe('runBackfill and the session', () => {
  it('sends every row within one session', async () => {
    expect(await run()).toMatchObject({ synced: 3, failed: 0 })
    expect(saved).toEqual(['one', 'two', 'three'])
  })

  it.each([
    ['another sign-in', nextSession],
    ['the same person signs in again', () => (startNewLocalData(), handLocalDataTo('a'))],
    ['an expired session', () => (h.auth.currentUser = null)]
  ])('ends with its session: %s', async (_, end) => {
    expect(await run(end)).toMatchObject({ synced: 1, failed: 0 })
    expect(saved).toEqual(['one'])
    expect(h.sync).toHaveBeenCalledOnce()
    expect(posts()).toHaveLength(1)
  })

  it('sends no row whose session ended while it was saved', async () => {
    insertLocalConversation.mockImplementationOnce(async () => {
      h.auth.currentUser = { uid: 'b' }
      return true
    })
    expect(await run()).toMatchObject({ synced: 0, failed: 0 })
    expect(h.sync).not.toHaveBeenCalled()
    expect(posts()).toEqual([])
  })
})
