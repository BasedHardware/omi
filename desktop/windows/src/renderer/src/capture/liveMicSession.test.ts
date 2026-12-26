import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import type { TranscriptionCallbacks } from '../lib/transcriptionClient'

// ── Mocks ─────────────────────────────────────────────────────────────────────
// Capture every startTranscription call so the test can drive its callbacks and
// assert the mode + clientConversationId passed on each (re)connect.
type Call = {
  source: string
  cb: TranscriptionCallbacks
  mode?: string
  clientConversationId?: string
}
const calls: Call[] = []
const stop = vi.fn()
const finalizeHandle = vi.fn()
const reconnect = vi.fn()

// Preserve the module's real exports (liveRescue's isRetryableDropError now
// calls the real isQuotaExhaustedMessage from this module) and mock only
// startTranscription.
vi.mock('../lib/transcriptionClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/transcriptionClient')>()
  return {
    ...actual,
    startTranscription: vi.fn(
      async (
        source: string,
        cb: TranscriptionCallbacks,
        mode?: string,
        clientConversationId?: string
      ) => {
        calls.push({ source, cb, mode, clientConversationId })
        return { stop, finalize: finalizeHandle, reconnect, longReconnectBuffer: flag.longBuffer }
      }
    )
  }
})

const flag = vi.hoisted(() => ({ longBuffer: true, boundary: false }))
const auth = vi.hoisted(() => ({ currentUser: null as { uid: string } | null }))
vi.mock('../lib/firebase', () => ({ auth }))

vi.mock('../lib/liveConversation', () => ({
  isConversationBoundary: () => flag.boundary,
  onFinalizeRequest: () => () => {}
}))

vi.mock('../lib/voice/injectedTranscript', () => ({
  isInjectedLineId: () => false
}))

const storeSegments: { id?: string; speaker?: string; text: string }[] = []
vi.mock('./liveStore', () => ({
  captureLiveStore: {
    reset: vi.fn(() => {
      storeSegments.length = 0
    }),
    setStatus: vi.fn(),
    appendLine: vi.fn((l: { id?: string; speaker?: string; text: string }) =>
      storeSegments.push(l)
    ),
    saved: vi.fn(),
    getSegments: () => storeSegments
  }
}))

const syncLocalConversation = vi.fn(async (_row: unknown) => ({
  status: 'done',
  cloudId: 'c1',
  deduped: false
}))
vi.mock('../lib/sync/conversationSync', () => ({
  syncLocalConversation: (row: unknown) => syncLocalConversation(row)
}))

const track = vi.hoisted(() => vi.fn())
vi.mock('../lib/recordingRecovery', () => ({ trackRecordingRecovery: track }))

import {
  getLocalDataId,
  handLocalDataTo,
  startNewLocalData,
  takesRecording
} from '../../../main/rewind/rewindAccount'
import {
  getLiveMicSessionHealth,
  holdLiveMicResume,
  isLiveMicSessionActive,
  startLiveMicSession,
  waitForLiveMicSessionReady
} from './liveMicSession'
import {
  MAX_RECONNECT_ATTEMPTS,
  RESUME_INTERVAL_MS,
  RESUME_MIN_GAP_MS,
  STABLE_CONNECTION_MS
} from './liveRescue'
import { LISTEN_CLOSED_ERROR, LISTEN_TRANSPORT_ERROR } from '../lib/transcriptionClient'

// The real rule of the main process.
const insertLocalConversation = vi.fn(async (_row: unknown, id: number, owner: string) =>
  takesRecording(id, owner)
)
const localDataId = async (): Promise<number> => getLocalDataId()
const notifyConversationsChanged = vi.fn()

/** The callbacks the most recent (re)connect registered. */
function latest(): Call {
  return calls[calls.length - 1]
}

beforeEach(() => {
  vi.useFakeTimers()
  // Reconnect delay now carries decorrelating jitter (rand()*1s). Pin rand to 0 so
  // the delay equals the exact exponential base these timing assertions advance by.
  vi.spyOn(Math, 'random').mockReturnValue(0)
  flag.longBuffer = true
  flag.boundary = false
  auth.currentUser = { uid: 'a' }
  startNewLocalData()
  handLocalDataTo('a')
  calls.length = 0
  storeSegments.length = 0
  stop.mockClear()
  reconnect.mockClear()
  syncLocalConversation.mockClear()
  insertLocalConversation.mockClear()
  notifyConversationsChanged.mockClear()
  vi.stubGlobal('window', {
    omi: { insertLocalConversation, localDataId, notifyConversationsChanged }
  })
  if (!globalThis.crypto?.randomUUID) {
    let n = 0
    vi.stubGlobal('crypto', { randomUUID: () => `uuid-${n++}` })
  }
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('startLiveMicSession', () => {
  it('opens a conversation-mode /v4/listen session with a client_conversation_id', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0) // fire the deferred initial connect
    expect(calls).toHaveLength(1)
    expect(latest().source).toBe('mic')
    expect(latest().mode).toBe('conversation')
    expect(latest().clientConversationId).toBeTruthy()
    ctrl.stop()
  })

  it('reconnects on a drop and RESUMES the same conversation id', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    const firstId = latest().clientConversationId
    // Prove it was live, then drop the socket.
    latest().cb.onBackend('omi')
    latest().cb.onError(new Error('socket dropped'))
    // Backoff for the 1st reconnect is 2s (min(2^1, 32)s).
    await vi.advanceTimersByTimeAsync(2000)
    expect(calls).toHaveLength(2)
    expect(latest().clientConversationId).toBe(firstId) // resume, not a new conversation
    ctrl.stop()
  })

  it('after exhausting reconnects, rescues the recording via a from-segments upload', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    // Capture enough speech that the rescue is worth uploading (≥ 5 words).
    latest().cb.onSegments?.([
      { id: 's1', text: 'this is a genuine long enough sentence', is_user: true, start: 0, end: 2 }
    ])
    // Drive drops until the reconnect budget is spent. Each onError schedules the
    // next attempt; advance past the (capped) backoff so the next connect fires.
    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS; i++) {
      latest().cb.onError(new Error('outage'))
      await vi.advanceTimersByTimeAsync(32000)
    }
    // Budget spent — the next drop triggers the rescue instead of another reconnect.
    latest().cb.onError(new Error('outage'))
    await vi.advanceTimersByTimeAsync(0)

    expect(insertLocalConversation).toHaveBeenCalledOnce()
    const row = insertLocalConversation.mock.calls[0][0] as unknown as {
      syncState: string
      segments: { text: string }[]
      transcript: string
    }
    // Inserted 'unconfirmed' so the outbox dedupes against the cloud before posting
    // (never double-creates if the backend also finalized the pre-drop audio).
    expect(row.syncState).toBe('unconfirmed')
    expect(row.segments).toHaveLength(1)
    expect(row.transcript).toContain('genuine long enough sentence')
    expect(syncLocalConversation).toHaveBeenCalledOnce()
    ctrl.stop()
  })

  it('keeps backing off when sockets open but drop before delivering text (SCA-7923 loop)', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    // Each connection opens (onBackend) and drops seconds later without a line.
    // Before the fix the open reset the budget, so every reconnect waited ~2s forever.
    for (const delay of [2000, 4000, 8000, 16000, 32000]) {
      latest().cb.onBackend('omi')
      await vi.advanceTimersByTimeAsync(5000) // well under STABLE_CONNECTION_MS
      const before = calls.length
      latest().cb.onError(new Error('socket dropped'))
      await vi.advanceTimersByTimeAsync(delay - 1)
      expect(calls).toHaveLength(before) // not yet: the backoff grew
      await vi.advanceTimersByTimeAsync(1)
      expect(calls).toHaveLength(before + 1)
    }
    ctrl.stop()
  })

  it('exhausts the budget for an open-then-drop loop instead of reconnecting forever', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS; i++) {
      latest().cb.onBackend('omi')
      latest().cb.onError(new Error('socket dropped'))
      await vi.advanceTimersByTimeAsync(32000)
    }
    const attempts = calls.length
    latest().cb.onBackend('omi')
    latest().cb.onError(new Error('socket dropped'))
    await vi.advanceTimersByTimeAsync(60_000)
    expect(calls).toHaveLength(attempts) // budget spent: no further reconnect
    expect(getLiveMicSessionHealth()).toBe('failed')
    ctrl.stop()
  })

  it('resets the backoff after a connection that stayed up long enough', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    // Two quick open-then-drops climb the backoff to the 4s step...
    latest().cb.onBackend('omi')
    latest().cb.onError(new Error('socket dropped'))
    await vi.advanceTimersByTimeAsync(2000)
    latest().cb.onBackend('omi')
    latest().cb.onError(new Error('socket dropped'))
    await vi.advanceTimersByTimeAsync(4000)
    // ...then a socket that stays up past STABLE_CONNECTION_MS drops: fresh 2s step.
    latest().cb.onBackend('omi')
    await vi.advanceTimersByTimeAsync(STABLE_CONNECTION_MS)
    const before = calls.length
    latest().cb.onError(new Error('socket dropped'))
    await vi.advanceTimersByTimeAsync(2000)
    expect(calls).toHaveLength(before + 1)
    ctrl.stop()
  })

  it('does NOT reconnect on a quota/entitlement error — surfaces it immediately', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onError(
      new Error('Omi transcription stopped: free Omi transcription quota is used up (1008)')
    )
    // Give any (wrongly-scheduled) reconnect ample time to fire — none should.
    await vi.advanceTimersByTimeAsync(60_000)
    expect(calls).toHaveLength(1)
    expect(insertLocalConversation).not.toHaveBeenCalled()
    ctrl.stop()
  })

  it('does NOT rescue a trivial blip (< 5 words) on exhaustion', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onSegments?.([{ id: 's1', text: 'hi there', is_user: true, start: 0, end: 1 }])
    for (let i = 0; i <= MAX_RECONNECT_ATTEMPTS; i++) {
      latest().cb.onError(new Error('outage'))
      await vi.advanceTimersByTimeAsync(32000)
    }
    expect(insertLocalConversation).not.toHaveBeenCalled()
    ctrl.stop()
  })

  it('reports active while running and clears on stop (C6 defer signal)', async () => {
    const ctrl = startLiveMicSession()
    expect(isLiveMicSessionActive()).toBe(true)
    expect(getLiveMicSessionHealth()).toBe('connecting')
    await vi.advanceTimersByTimeAsync(0)
    const ready = waitForLiveMicSessionReady()
    latest().cb.onBackend('omi')
    await expect(ready).resolves.toBe(true)
    expect(getLiveMicSessionHealth()).toBe('ready')
    ctrl.stop()
    expect(isLiveMicSessionActive()).toBe(false)
    expect(getLiveMicSessionHealth()).toBe('inactive')
    ctrl.stop() // idempotent — must not drive the count negative
    expect(isLiveMicSessionActive()).toBe(false)
  })

  it('reports terminal startup failure to delegated meeting readiness', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    const ready = waitForLiveMicSessionReady()

    latest().cb.onError(new Error('Omi transcription unavailable (not signed in)'))

    await expect(ready).resolves.toBe(false)
    expect(getLiveMicSessionHealth()).toBe('failed')
    ctrl.stop()
  })
})

// WIN-AUDIO-002: a connected-then-closed socket reopens the SAME session in place,
// so capture keeps feeding and the main process buffers PCM across the backoff.
describe('startLiveMicSession in-place reconnect', () => {
  const closed = (message = 'Omi transcription stopped: Omi /v4/listen closed (1006)'): Error =>
    Object.assign(new Error(message), { name: LISTEN_CLOSED_ERROR })

  it('reconnects the live handle instead of restarting the lane', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    latest().cb.onError(closed())
    await vi.advanceTimersByTimeAsync(1999)
    expect(reconnect).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(reconnect).toHaveBeenCalledOnce()
    expect(stop).not.toHaveBeenCalled()
    expect(calls).toHaveLength(1)
    // The reconnected socket reports the backend on the first call's callbacks.
    latest().cb.onBackend('omi')
    expect(getLiveMicSessionHealth()).toBe('ready')
    ctrl.stop()
  })

  const speak = (): void =>
    latest().cb.onLine({ id: 's1', speaker: 'You', text: 'one two three four five six' })

  it('an outage longer than the silence timeout does not end the session holding its audio', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    speak()
    latest().cb.onError(closed())
    // 180s down: every reopen fails, and no text can arrive.
    for (let s = 0; s < 180; s++) {
      await vi.advanceTimersByTimeAsync(1000)
      if (reconnect.mock.calls.length > 0) {
        reconnect.mockClear()
        latest().cb.onError(closed())
      }
    }
    expect(stop).not.toHaveBeenCalled()
    // Back up: the replay gets a full silence window to produce text, then it ends as usual.
    latest().cb.onBackend('omi')
    await vi.advanceTimersByTimeAsync(29_000)
    expect(stop).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1000)
    expect(stop).toHaveBeenCalledOnce()
    ctrl.stop()
  })

  it('a switch change during an outage does not end a session that is holding audio', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    speak()
    latest().cb.onError(closed())
    flag.longBuffer = false // the account setting refreshed; this session opened with it on
    await vi.advanceTimersByTimeAsync(31_000)
    expect(stop).not.toHaveBeenCalled()
    ctrl.stop()
  })

  it('a five-letter japanese reply after a pause does not become its own conversation', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    latest().cb.onLine({ id: 's1', speaker: 'You', text: 'こんにちは' })
    await vi.advanceTimersByTimeAsync(31_000)
    expect(stop).not.toHaveBeenCalled()
    expect(calls).toHaveLength(1)
    ctrl.stop()
  })

  it('a japanese sentence is rescued when the connection never comes back', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onSegments?.([
      {
        id: 's1',
        text: '庭のパーティーを土曜日の午後に移しました',
        is_user: true,
        start: 0,
        end: 4
      }
    ])
    for (let i = 0; i <= MAX_RECONNECT_ATTEMPTS; i++) {
      latest().cb.onError(new Error('outage'))
      await vi.advanceTimersByTimeAsync(32_000)
    }
    expect(insertLocalConversation).toHaveBeenCalledOnce()
    ctrl.stop()
  })

  it('starts a fresh conversation on the next silence after reconnects are exhausted', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    speak()
    latest().cb.onError(closed())
    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS; i++) {
      await vi.advanceTimersByTimeAsync(32_000)
      latest().cb.onError(closed())
    }
    expect(getLiveMicSessionHealth()).toBe('failed')
    expect(calls).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(30_000)
    expect(calls).toHaveLength(2)
    expect(calls[1].clientConversationId).not.toBe(calls[0].clientConversationId)
    latest().cb.onBackend('omi')
    expect(getLiveMicSessionHealth()).toBe('ready')
    ctrl.stop()
  })

  // The test above covers a one-off live view and the kill switch: canResume() is false.
  it('with resuming available, only the resume starts a session, not the silence', async () => {
    const ctrl = startLiveMicSession(() => true)
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    speak()
    latest().cb.onError(closed())
    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS; i++) {
      await vi.advanceTimersByTimeAsync(32_000)
      latest().cb.onError(closed())
    }
    await vi.advanceTimersByTimeAsync(RESUME_INTERVAL_MS - 1)
    expect(calls).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(calls).toHaveLength(2)
    latest().cb.onBackend('omi')
    await vi.advanceTimersByTimeAsync(2 * RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(2)
    ctrl.stop()
  })

  it('a session the next silence restarted is not replaced when resuming is turned on', async () => {
    let canResume = false
    const ctrl = startLiveMicSession(() => canResume)
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    speak()
    latest().cb.onError(closed())
    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS; i++) {
      await vi.advanceTimersByTimeAsync(32_000)
      latest().cb.onError(closed())
    }
    await vi.advanceTimersByTimeAsync(30_000)
    latest().cb.onBackend('omi')
    canResume = true
    await vi.advanceTimersByTimeAsync(2 * RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(2)
    ctrl.stop()
  })

  it('kill switch: silence during an outage ends the session as before', async () => {
    flag.longBuffer = false
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    speak()
    latest().cb.onError(closed())
    await vi.advanceTimersByTimeAsync(30_000)
    expect(stop).toHaveBeenCalledOnce()
    ctrl.stop()
  })

  it('keeps backing off across in-place reconnects, then stops and rescues', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS; i++) {
      latest().cb.onBackend('omi')
      latest().cb.onError(closed())
      await vi.advanceTimersByTimeAsync(32000)
    }
    expect(reconnect).toHaveBeenCalledTimes(MAX_RECONNECT_ATTEMPTS)
    expect(stop).not.toHaveBeenCalled()
    latest().cb.onError(closed())
    await vi.advanceTimersByTimeAsync(60_000)
    expect(stop).toHaveBeenCalledOnce()
    expect(reconnect).toHaveBeenCalledTimes(MAX_RECONNECT_ATTEMPTS)
    expect(getLiveMicSessionHealth()).toBe('failed')
    ctrl.stop()
  })

  it('a failed reopen handshake retries in place instead of tearing down the session', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    latest().cb.onError(closed())
    await vi.advanceTimersByTimeAsync(2000)
    expect(reconnect).toHaveBeenCalledOnce()
    // The reopen fails its handshake (ECONNREFUSED) while the network is still down.
    latest().cb.onError(
      Object.assign(new Error('connect ECONNREFUSED'), { name: LISTEN_TRANSPORT_ERROR })
    )
    await vi.advanceTimersByTimeAsync(4000)
    expect(reconnect).toHaveBeenCalledTimes(2)
    expect(stop).not.toHaveBeenCalled()
    expect(calls).toHaveLength(1)
    ctrl.stop()
  })

  it('a failed reopen reporting both error and close spends one retry attempt', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    latest().cb.onError(closed())
    await vi.advanceTimersByTimeAsync(2000)
    expect(reconnect).toHaveBeenCalledOnce()
    // ws emits 'error' then 'close' for one failed handshake; the close of a session
    // that was ready once arrives as a post-connect close.
    latest().cb.onError(
      Object.assign(new Error('connect ECONNREFUSED'), { name: LISTEN_TRANSPORT_ERROR })
    )
    latest().cb.onError(closed())
    // One failure schedules one reopen (2nd backoff step, 4s); the duplicate schedules none.
    await vi.advanceTimersByTimeAsync(4000)
    expect(reconnect).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(8000)
    expect(reconnect).toHaveBeenCalledTimes(2)
    expect(getLiveMicSessionHealth()).not.toBe('failed')
    expect(stop).not.toHaveBeenCalled()
    ctrl.stop()
  })

  it('a quota close stops the handle and never reconnects', async () => {
    const ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onBackend('omi')
    latest().cb.onError(
      closed('Omi transcription stopped: free Omi transcription quota is used up (1008)')
    )
    await vi.advanceTimersByTimeAsync(60_000)
    expect(stop).toHaveBeenCalledOnce()
    expect(reconnect).not.toHaveBeenCalled()
    expect(calls).toHaveLength(1)
    ctrl.stop()
  })
})

describe('always-on resume after the reconnect budget is spent', () => {
  let network: EventTarget
  let command: (cmd: { type: string }) => void
  let ctrl: ReturnType<typeof startLiveMicSession>

  beforeEach(() => {
    track.mockClear()
    network = new EventTarget()
    vi.stubGlobal('window', {
      omi: {
        insertLocalConversation,
        localDataId,
        notifyConversationsChanged,
        onCaptureCommand: (cb: typeof command) => {
          command = cb
          return () => {
            command = () => {}
          }
        }
      },
      addEventListener: network.addEventListener.bind(network),
      removeEventListener: network.removeEventListener.bind(network)
    })
  })
  afterEach(() => ctrl.stop())

  const networkBack = (): boolean => network.dispatchEvent(new Event('online'))

  async function failTenReconnects(message = 'outage', canResume = () => true): Promise<void> {
    ctrl = startLiveMicSession(canResume)
    await vi.advanceTimersByTimeAsync(0)
    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS; i++) {
      latest().cb.onError(new Error(message))
      await vi.advanceTimersByTimeAsync(32_000)
    }
    latest().cb.onError(new Error(message))
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1)
    expect(getLiveMicSessionHealth()).toBe('failed')
  }

  it('starts a new session when the network returns, and reports the recovery', async () => {
    await failTenReconnects()
    const lostId = latest().clientConversationId
    await vi.advanceTimersByTimeAsync(RESUME_MIN_GAP_MS)
    networkBack()
    await vi.advanceTimersByTimeAsync(0)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 2)
    expect(latest().clientConversationId).not.toBe(lostId)
    latest().cb.onBackend('omi')
    expect(getLiveMicSessionHealth()).toBe('ready')
    latest().cb.onLine({ id: 'n1', text: 'back again' })
    expect(track.mock.calls.map((c) => c[0].outcome)).toEqual(['degraded', 'recovered'])
    expect(track.mock.calls[1][1]).toEqual({ outage_seconds: 10 })
  })

  it('starts a new session when the PC wakes', async () => {
    await failTenReconnects()
    await vi.advanceTimersByTimeAsync(RESUME_MIN_GAP_MS)
    command({ type: 'system-wake' })
    await vi.advanceTimersByTimeAsync(0)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 2)
  })

  it('tries once a minute while the outage lasts, without restarting the short backoff', async () => {
    await failTenReconnects()
    for (let i = 1; i <= 3; i++) {
      await vi.advanceTimersByTimeAsync(RESUME_INTERVAL_MS - 1)
      expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + i)
      await vi.advanceTimersByTimeAsync(1)
      expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1 + i)
      latest().cb.onBackend('omi') // an open that drops at once is not recovery
      latest().cb.onError(new Error('outage'))
    }
    expect(track).toHaveBeenCalledOnce() // one outage, one event
  })

  it('a flapping network cannot retry faster than the minimum gap', async () => {
    await failTenReconnects()
    for (let i = 0; i < 9; i++) {
      networkBack()
      await vi.advanceTimersByTimeAsync(1000)
    }
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1)
    await vi.advanceTimersByTimeAsync(1000)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 2)
  })

  it.each([
    'Unexpected server response: 403',
    'Omi transcription stopped: Omi /v4/listen closed (1008) Auth error',
    'Firebase: Error (auth/user-token-expired).'
  ])('never retries a sign-in refusal: %s', async (message) => {
    await failTenReconnects(message)
    networkBack()
    await vi.advanceTimersByTimeAsync(10 * RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1)
  })

  it('never retries a quota refusal', async () => {
    ctrl = startLiveMicSession(() => true)
    await vi.advanceTimersByTimeAsync(0)
    latest().cb.onError(new Error('trial_expired'))
    networkBack()
    await vi.advanceTimersByTimeAsync(10 * RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(1)
  })

  it('stays stopped while the setting (or the switch) is off, and resumes once it is on', async () => {
    let on = false
    await failTenReconnects('outage', () => on)
    networkBack()
    await vi.advanceTimersByTimeAsync(5 * RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1)
    expect(track).not.toHaveBeenCalled()
    on = true
    await vi.advanceTimersByTimeAsync(RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 2)
  })

  it('does not open a second mic lane next to a meeting that owns the mic', async () => {
    await failTenReconnects()
    const release = holdLiveMicResume()
    await vi.advanceTimersByTimeAsync(3 * RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1)
    release()
    await vi.advanceTimersByTimeAsync(RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 2)
  })

  it('drops a resume attempt that is still connecting when a meeting takes the mic', async () => {
    await failTenReconnects()
    await vi.advanceTimersByTimeAsync(RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 2)
    stop.mockClear()
    const release = holdLiveMicResume()
    expect(stop).toHaveBeenCalledOnce()
    latest().cb.onBackend('omi') // too late: the meeting owns the mic
    expect(getLiveMicSessionHealth()).toBe('failed')
    await vi.advanceTimersByTimeAsync(3 * RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 2)
    release()
    await vi.advanceTimersByTimeAsync(RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 3)
  })

  it('a meeting does not restart capture that a refusal ended', async () => {
    await failTenReconnects()
    await vi.advanceTimersByTimeAsync(RESUME_INTERVAL_MS)
    latest().cb.onError(new Error('trial_expired'))
    holdLiveMicResume()()
    await vi.advanceTimersByTimeAsync(5 * RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 2)
  })

  it('stop() (sign-out or setting off) ends the retries', async () => {
    await failTenReconnects()
    ctrl.stop()
    networkBack()
    await vi.advanceTimersByTimeAsync(5 * RESUME_INTERVAL_MS)
    expect(calls).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1)
  })
})

describe('a rescued recording and the session', () => {
  let ctrl: ReturnType<typeof startLiveMicSession>
  afterEach(() => ctrl.stop())

  const speak = (): void =>
    latest().cb.onSegments?.([
      { id: 's1', text: 'this is a genuine long enough sentence', is_user: true, start: 0, end: 2 }
    ])
  /** Speech, then an outage that outlasts every reconnect. `during` runs early in it. */
  async function outage(during = (): void => {}): Promise<void> {
    speak()
    latest().cb.onError(new Error('outage'))
    during()
    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS; i++) {
      await vi.advanceTimersByTimeAsync(32_000)
      latest().cb.onError(new Error('outage'))
    }
    await vi.advanceTimersByTimeAsync(0)
    expect(insertLocalConversation).toHaveBeenCalledOnce()
  }
  const outcome = (): Promise<boolean> => insertLocalConversation.mock.results[0].value
  const nextSession = (uid: string): void => {
    auth.currentUser = { uid }
    startNewLocalData()
    handLocalDataTo(uid)
  }
  beforeEach(async () => {
    ctrl = startLiveMicSession()
    await vi.advanceTimersByTimeAsync(0)
  })

  it('is saved and uploaded within one session', async () => {
    await outage()
    expect(await outcome()).toBe(true)
    expect(notifyConversationsChanged).toHaveBeenCalledOnce()
    expect(syncLocalConversation).toHaveBeenCalledOnce()
  })

  it('is saved but not uploaded when the session expired', async () => {
    await outage(() => (auth.currentUser = null))
    expect(await outcome()).toBe(true)
    expect(notifyConversationsChanged).toHaveBeenCalledOnce()
    expect(syncLocalConversation).not.toHaveBeenCalled()
  })

  it.each(['b', 'a'])('is neither saved nor uploaded in the next session: %s', async (uid) => {
    await outage(() => nextSession(uid))
    expect(await outcome()).toBe(false)
    expect(notifyConversationsChanged).not.toHaveBeenCalled()
    expect(syncLocalConversation).not.toHaveBeenCalled()
  })

  it.each(['a new session of ours', 'a boundary of the server'])(
    'belongs to the session its own conversation started in, after %s',
    async (how) => {
      nextSession('b')
      if (how === 'a boundary of the server') {
        flag.boundary = true
        latest().cb.onEvent?.({} as never)
        flag.boundary = false
      } else {
        ctrl.stop()
        ctrl = startLiveMicSession()
        nextSession('b')
        await vi.advanceTimersByTimeAsync(0)
      }
      await outage()
      expect(await outcome()).toBe(true)
      expect(syncLocalConversation).toHaveBeenCalledOnce()
    }
  )
})
