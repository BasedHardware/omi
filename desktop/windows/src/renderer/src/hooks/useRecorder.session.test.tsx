// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  navigate: vi.fn(),
  sync: vi.fn(async () => ({ status: 'done' })),
  invalidate: vi.fn()
}))
vi.mock('react-router-dom', () => ({ useNavigate: () => h.navigate }))
vi.mock('../lib/firebase', () => ({ auth: h.auth }))
vi.mock('../lib/transcriptionClient', () => ({
  startTranscription: async (
    _: string,
    cb: { onLine: (line: object) => void; onSegments: (segments: object[]) => void }
  ) => {
    cb.onLine({ text: 'spoken words' })
    cb.onSegments([{ text: 'spoken words', is_user: true, start: 0, end: 1 }])
    return { stop: vi.fn(), finalize: vi.fn() }
  }
}))
vi.mock('../lib/pageCache', () => ({
  invalidateConversationsCache: h.invalidate,
  refreshCloudConversations: vi.fn()
}))
vi.mock('../lib/sync/conversationSync', () => ({ syncLocalConversation: h.sync }))

import {
  getLocalDataId,
  handLocalDataTo,
  startNewLocalData,
  takesRecording
} from '../../../main/rewind/rewindAccount'
import { useRecorder } from './useRecorder'

const saved: unknown[] = []
// The real rule of the main process.
const insertLocalConversation = async (c: unknown, id: number, owner: string): Promise<boolean> => {
  const taken = takesRecording(id, owner)
  if (taken) saved.push(c)
  return taken
}

/** A recording with system audio. `atEnd` runs while the last words are awaited. */
async function record(atEnd = (): void => {}): Promise<void> {
  const { result } = renderHook(() => useRecorder())
  await act(() => result.current.start({ system: true }))
  await act(async () => {
    const done = result.current.stop()
    await vi.advanceTimersByTimeAsync(1_000)
    atEnd()
    await vi.advanceTimersByTimeAsync(5_000)
    await done
  })
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  vi.spyOn(console, 'error').mockImplementation(() => {})
  vi.stubGlobal('alert', vi.fn())
  saved.length = 0
  h.auth.currentUser = { uid: 'a' }
  startNewLocalData()
  handLocalDataTo('a')
  ;(window as unknown as { omi: unknown }).omi = {
    insertLocalConversation,
    localDataId: async () => getLocalDataId(),
    notifyConversationsChanged: vi.fn(),
    captureCommand: vi.fn()
  }
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('a recording with system audio and the session', () => {
  it('is saved, opened and uploaded', async () => {
    await record()
    expect(saved).toHaveLength(1)
    expect(h.navigate).toHaveBeenCalledOnce()
    expect(h.sync).toHaveBeenCalledOnce()
  })

  it('is saved but not uploaded when the session expired', async () => {
    await record(() => (h.auth.currentUser = null))
    expect(saved).toHaveLength(1)
    expect(h.invalidate).toHaveBeenCalledOnce()
    expect(h.sync).not.toHaveBeenCalled()
    expect(alert).not.toHaveBeenCalled()
  })

  it.each(['b', 'a'])('is not saved, opened or uploaded in the next session: %s', async (uid) => {
    await record(() => {
      startNewLocalData()
      handLocalDataTo(uid)
      h.auth.currentUser = { uid }
    })
    expect(saved).toEqual([])
    expect(h.navigate).not.toHaveBeenCalled()
    expect(h.sync).not.toHaveBeenCalled()
  })

  it('goes no further than its own local data when the next sign-in is not set up yet', async () => {
    await record(() => (h.auth.currentUser = { uid: 'b' }))
    expect(saved).toHaveLength(1)
    expect(h.navigate).not.toHaveBeenCalled()
    expect(h.sync).not.toHaveBeenCalled()
  })

  it('says so when it cannot be saved', async () => {
    startNewLocalData()
    await record()
    expect(alert).toHaveBeenCalledOnce()
    expect(saved).toEqual([])
    expect(h.sync).not.toHaveBeenCalled()
  })
})
