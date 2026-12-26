// @vitest-environment jsdom
// The retention sweep's REQUEST-VOLUME contract. `retentionMode` is optional and
// falls back to 'dry-run'. The sweep only looks at local recordings, so no mode and no
// trigger may spend a request, and none may read or delete a memory: only the person
// deletes memories.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  get: vi.fn(),
  isCompletedUpload: vi.fn(),
  del: vi.fn(),
  fetchAllMemories: vi.fn(),
  deleteMemoriesPaced: vi.fn(),
  getPreferences: vi.fn(),
  invalidateConversationsCache: vi.fn()
}))

vi.mock('./apiClient', () => ({ omiApi: { get: h.get, delete: h.del } }))
vi.mock('./memoriesBulk', () => ({
  fetchAllMemories: h.fetchAllMemories,
  deleteMemoriesPaced: h.deleteMemoriesPaced
}))
vi.mock('./preferences', () => ({ getPreferences: h.getPreferences }))
vi.mock('./pageCache', () => ({
  invalidateConversationsCache: h.invalidateConversationsCache,
  isCompletedUpload: h.isCompletedUpload
}))

import { maybeStartRetentionSweep, runRetentionSweep } from './retentionSweep'
import { SCREEN_TAG } from './screenTag'

const listLocalConversations = vi.fn()
const pruneSyncedRecording = vi.fn(async () => true)
const deleteLocalConversation = vi.fn(async () => {})

/** Every backend call, including any that reads or deletes memories. */
const backendCalls = (): number =>
  [h.get, h.del, h.fetchAllMemories, h.deleteMemoriesPaced].reduce(
    (n, call) => n + call.mock.calls.length,
    0
  )

beforeEach(() => {
  vi.clearAllMocks()
  vi.spyOn(console, 'log').mockImplementation(() => {})
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  listLocalConversations.mockResolvedValue([])
  ;(globalThis as unknown as { window: Record<string, unknown> }).window.omi = {
    listLocalConversations,
    pruneSyncedRecording,
    deleteLocalConversation
  }
  h.isCompletedUpload.mockReturnValue(true)
  h.get.mockResolvedValue({ data: [] })
  h.fetchAllMemories.mockResolvedValue([])
  h.deleteMemoriesPaced.mockResolvedValue({ deleted: 0, failed: 0 })
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('scheduled passes', () => {
  it('spends nothing on a default install, where retentionMode is unset', async () => {
    // The exact production default: the key is absent from preferences entirely.
    h.getPreferences.mockReturnValue({})
    await runRetentionSweep('scheduled')
    expect(backendCalls()).toBe(0)
    expect(listLocalConversations).not.toHaveBeenCalled()
  })

  it('spends nothing when the user has explicitly chosen Preview', async () => {
    h.getPreferences.mockReturnValue({ retentionMode: 'dry-run' })
    await runRetentionSweep('scheduled')
    expect(backendCalls()).toBe(0)
    expect(listLocalConversations).not.toHaveBeenCalled()
  })

  it('spends nothing when retention is off', async () => {
    h.getPreferences.mockReturnValue({ retentionMode: 'off' })
    await runRetentionSweep('scheduled')
    expect(backendCalls()).toBe(0)
    expect(listLocalConversations).not.toHaveBeenCalled()
  })

  it('still runs in live mode, which is the mode that deletes something', async () => {
    h.getPreferences.mockReturnValue({ retentionMode: 'live' })
    await runRetentionSweep('scheduled')
    expect(listLocalConversations).toHaveBeenCalledTimes(1)
    expect(backendCalls()).toBe(0)
  })
})

describe('automatic cleanup boundaries', () => {
  const done = {
    id: 'short',
    kind: 'recording',
    transcript: 'hello',
    syncState: 'done',
    cloudId: 'cloud',
    startedAt: 1,
    endedAt: 2
  }
  beforeEach(() => {
    vi.useFakeTimers()
    listLocalConversations.mockResolvedValue([
      done,
      { ...done, id: 'long', kind: 'recording', transcript: 'This recording has five words' },
      { ...done, id: 'chat', kind: 'chat', transcript: '' }
    ])
    h.fetchAllMemories.mockResolvedValue([
      { id: 'app', content: 'Uses Warp', tags: ['omi-app-index'] },
      { id: 'screen', content: 'Reads the news', tags: [SCREEN_TAG] },
      { id: 'meta', content: 'The user has 12 memories stored.' },
      { id: 'kept', content: 'Plans a trip' },
      { id: 'duplicate', content: 'Plans a trip' }
    ])
    h.get.mockResolvedValue({
      headers: { 'x-omi-list-truncated': 'true' },
      data: [
        { id: 'locked', status: 'completed', is_locked: true, transcript_segments: [] },
        { id: 'missing', status: 'completed' },
        { id: 'empty', status: 'completed', transcript_segments: [] },
        { id: 'pending', status: 'completed', audio_pending: true, transcript_segments: [] },
        { id: 'processing', status: 'processing', transcript_segments: [] }
      ]
    })
  })

  it.each(['scheduled', 'manual'] as const)(
    '%s live cleanup, also when saved by an older version, prunes local recordings only',
    async (trigger) => {
      h.getPreferences.mockReturnValue({ retentionMode: 'live' })
      const pending = runRetentionSweep(trigger)
      await vi.runAllTimersAsync()
      await pending
      expect(backendCalls()).toBe(0)
      expect(deleteLocalConversation).not.toHaveBeenCalled()
      expect(pruneSyncedRecording).toHaveBeenCalledExactlyOnceWith('short', 'cloud', 2, 'hello')
    }
  )

  it.each(['live', 'dry-run'])(
    'keeps unsynced and unfinished recordings in %s',
    async (retentionMode) => {
      h.getPreferences.mockReturnValue({ retentionMode })
      listLocalConversations.mockResolvedValue([
        ...[undefined, 'local_only', 'pending', 'posting', 'unconfirmed', 'failed'].map(
          (syncState) => ({ ...done, syncState })
        ),
        ...[undefined, null, '', ' '].map((cloudId) => ({ ...done, cloudId })),
        { ...done, startedAt: 0 },
        { ...done, endedAt: 1 },
        { ...done, endedAt: Date.now() + 10000 },
        { ...done, title: 'renamed' },
        { ...done, kind: undefined }
      ])
      const pending = runRetentionSweep()
      await vi.runAllTimersAsync()
      await pending
      expect(h.isCompletedUpload).not.toHaveBeenCalled()
      expect(pruneSyncedRecording).not.toHaveBeenCalled()
      expect(deleteLocalConversation).not.toHaveBeenCalled()
      expect(console.log).not.toHaveBeenCalled()
      expect(backendCalls()).toBe(0)
    }
  )

  it.each([false, true])(
    'requires matching server completion, including after a wait (%s)',
    async (initial) => {
      h.getPreferences.mockReturnValue({ retentionMode: 'live' })
      h.isCompletedUpload.mockReturnValueOnce(initial).mockReturnValue(false)
      await runRetentionSweep('scheduled')
      expect(h.isCompletedUpload).toHaveBeenCalledWith('short', 'cloud', 'hello')
      expect(pruneSyncedRecording).not.toHaveBeenCalled()
      expect(deleteLocalConversation).not.toHaveBeenCalled()
    }
  )

  it('stops when deleting is turned off during a pass', async () => {
    let retentionMode = 'live'
    h.getPreferences.mockImplementation(() => ({ retentionMode }))
    listLocalConversations.mockResolvedValue([done, { ...done, id: 'next' }])
    const pass = runRetentionSweep('scheduled')
    await vi.advanceTimersByTimeAsync(50)
    retentionMode = 'dry-run'
    await vi.advanceTimersByTimeAsync(1_000)
    await pass
    expect(pruneSyncedRecording).toHaveBeenCalledExactlyOnceWith('short', 'cloud', 2, 'hello')
  })

  it('previews the same candidates without reading the cloud or deleting anything', async () => {
    h.getPreferences.mockReturnValue({ retentionMode: 'dry-run' })
    await runRetentionSweep('manual')
    expect(console.log).toHaveBeenCalledExactlyOnceWith(
      '[retention] DRY-RUN would remove 1 local recordings'
    )
    expect(backendCalls()).toBe(0)
    expect(deleteLocalConversation).not.toHaveBeenCalled()
    expect(pruneSyncedRecording).not.toHaveBeenCalled()
  })
})

describe('manual passes', () => {
  it('runs the Preview the user just asked for', async () => {
    // Pressing Preview in Settings is the trigger that makes the mode's advertised
    // "logs what it would delete" true, so this path must still do the work.
    h.getPreferences.mockReturnValue({ retentionMode: 'dry-run' })
    await runRetentionSweep('manual')
    expect(listLocalConversations).toHaveBeenCalledTimes(1)
    expect(backendCalls()).toBe(0)
  })

  it('still respects off — the one mode that means do nothing', async () => {
    h.getPreferences.mockReturnValue({ retentionMode: 'off' })
    await runRetentionSweep('manual')
    expect(backendCalls()).toBe(0)
    expect(listLocalConversations).not.toHaveBeenCalled()
  })
})

// Kept last on purpose: `started` is a module-level latch with no reset seam, so
// maybeStartRetentionSweep can only be exercised once per module instance.
describe('the scheduler wiring', () => {
  it('costs a default install nothing for the first two hours of uptime', async () => {
    // The guard above only helps if the scheduler keeps passing 'scheduled'. This is
    // the end-to-end version of that: launch the real timers on a default install and
    // let four sweep windows go by.
    vi.useFakeTimers()
    try {
      h.getPreferences.mockReturnValue({})
      maybeStartRetentionSweep()
      await vi.advanceTimersByTimeAsync(8_000) // the deferred startup pass
      expect(backendCalls()).toBe(0)
      await vi.advanceTimersByTimeAsync(2 * 60 * 60 * 1000) // 4 x 30-minute windows
      expect(backendCalls()).toBe(0)
    } finally {
      vi.useRealTimers()
    }
  })
})
