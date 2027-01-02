import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { TranscriptionCallbacks } from '../lib/transcriptionClient'

type Lane = {
  cb: TranscriptionCallbacks
  stop: ReturnType<typeof vi.fn>
  reconnect: ReturnType<typeof vi.fn>
}
const h = vi.hoisted(() => ({
  lanes: { mic: [] as unknown[], system: [] as unknown[] },
  offline: false,
  health: 'ready',
  onHealth: (_: string): void => {}
}))
const lanes = h.lanes as { mic: Lane[]; system: Lane[] }

vi.mock('../lib/firebase', () => ({
  auth: { currentUser: { uid: 'a' } },
  onAuthStateChanged: () => () => {}
}))
vi.mock('../lib/ownerGuard', () => ({ captureOwner: () => () => true }))
vi.mock('../lib/omiListenClient', () => ({ LISTEN_TRANSPORT_ERROR: 'ListenTransportError' }))
vi.mock('../lib/transcriptionClient', async (original) => ({
  ...(await original<typeof import('../lib/transcriptionClient')>()),
  startTranscription: vi.fn(async (source: 'mic' | 'system', cb: TranscriptionCallbacks) => {
    const lane = { cb, stop: vi.fn(), reconnect: vi.fn() }
    h.lanes[source].push(lane)
    if (h.offline) {
      const error = Object.assign(new Error('getaddrinfo ENOTFOUND'), {
        name: 'ListenTransportError'
      })
      cb.onError(error)
      throw error
    }
    cb.onBackend('omi')
    return { ...lane, finalize: vi.fn(), longReconnectBuffer: false }
  })
}))
vi.mock('./liveMicSession', () => ({
  getLiveMicSessionHealth: () => h.health,
  holdLiveMicResume: () => () => {},
  waitForLiveMicSessionReady: vi.fn(async () => true),
  onLiveMicSessionHealth: (listener: (health: string) => void) => {
    h.onHealth = listener
    return () => {}
  }
}))

import { MAX_RECONNECT_ATTEMPTS } from './liveRescue'
import { startMeetingSession } from './meetingSession'

const insertLocalConversation = vi.fn(async (_: { transcript: string }): Promise<void> => {})
const PAST_LAST_RETRY_MS = 10 * 60_000

const dropped = (code = 1006): Error =>
  Object.assign(new Error(`Omi transcription stopped: Omi /v4/listen closed (${code})`), {
    name: 'ListenClosedError'
  })
const reset = (): Error =>
  Object.assign(new Error('read ECONNRESET'), { name: 'ListenTransportError' })

async function start() {
  const onError = vi.fn()
  const session = await startMeetingSession({ appName: 'Zoom', onError })
  return { onError, session }
}

beforeEach(() => {
  vi.useFakeTimers()
  lanes.mic.length = 0
  lanes.system.length = 0
  h.offline = false
  h.health = 'ready'
  insertLocalConversation.mockClear()
  vi.stubGlobal('localStorage', { getItem: () => 'a' }) // this computer's data is theirs
  vi.stubGlobal('window', { omi: { insertLocalConversation, notifyConversationsChanged: vi.fn() } })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('meeting capture through a network drop', () => {
  it('reopens the system lane once after a pause and saves both halves once', async () => {
    const { onError, session } = await start()
    lanes.system[0].cb.onLine({ id: 'a', text: 'before the drop' })
    // A reset socket reports the error and then its close.
    lanes.system[0].cb.onError(reset())
    lanes.system[0].cb.onError(dropped())
    expect(lanes.system[0].stop).toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1_000)
    expect(lanes.system).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(5_000)
    expect(lanes.system).toHaveLength(2)
    lanes.system[1].cb.onLine({ id: 'b', text: 'after the drop' })

    const stopping = session.stop()
    await vi.runAllTimersAsync()
    await stopping
    expect(onError).not.toHaveBeenCalled()
    const saved = insertLocalConversation.mock.calls[0][0].transcript
    expect(saved.match(/before the drop/g)).toHaveLength(1)
    expect(saved.match(/after the drop/g)).toHaveLength(1)
  })

  it('reports once, only after the last try, when the network stays away', async () => {
    const { onError } = await start()
    h.offline = true
    lanes.system[0].cb.onError(dropped())
    await vi.advanceTimersByTimeAsync(60_000)
    expect(onError).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(PAST_LAST_RETRY_MS)
    expect(lanes.system).toHaveLength(1 + MAX_RECONNECT_ATTEMPTS)
    expect(onError).toHaveBeenCalledOnce()
  })

  it('gives up on a lane that opens and drops again without a word', async () => {
    const { onError } = await start()
    for (let i = 0; i <= MAX_RECONNECT_ATTEMPTS; i++) {
      lanes.system.at(-1)!.cb.onError(dropped())
      await vi.advanceTimersByTimeAsync(40_000)
    }
    expect(lanes.system).toHaveLength(1 + MAX_RECONNECT_ATTEMPTS)
    expect(onError).toHaveBeenCalledOnce()
  })

  it('stops retrying when the meeting is stopped', async () => {
    const { onError, session } = await start()
    lanes.system[0].cb.onError(dropped())
    const stopping = session.stop()
    await vi.advanceTimersByTimeAsync(PAST_LAST_RETRY_MS)
    await stopping
    expect(lanes.system).toHaveLength(1)
    expect(onError).not.toHaveBeenCalled()
  })

  it.each([
    ['a used-up plan', Object.assign(new Error('quota is used up (1008)'), dropped(1008))],
    ['a refused sign-in', new Error('Omi /v4/listen closed (1008) Invalid token')],
    ['a missing device', new Error('Requested device not found')]
  ])('reports %s at once', async (what, error) => {
    error.name = what === 'a missing device' ? 'NotFoundError' : 'ListenClosedError'
    const { onError } = await start()
    lanes.system[0].cb.onError(error)
    await vi.advanceTimersByTimeAsync(PAST_LAST_RETRY_MS)
    expect(onError).toHaveBeenCalledOnce()
    expect(lanes.system).toHaveLength(1)
  })

  it("reopens the meeting's own mic in place after the same drop", async () => {
    h.health = 'inactive'
    const { onError } = await start()
    lanes.mic[0].cb.onError(dropped())
    await vi.advanceTimersByTimeAsync(5_000)
    expect(lanes.mic[0].reconnect).toHaveBeenCalledOnce()
    expect(lanes.mic).toHaveLength(1)
    expect(lanes.mic[0].stop).not.toHaveBeenCalled()
    expect(onError).not.toHaveBeenCalled()
  })

  it('waits while the always-on mic reconnects, and reports when it fails', async () => {
    const { onError } = await start()
    h.onHealth('connecting')
    expect(onError).not.toHaveBeenCalled()
    h.onHealth('failed')
    expect(onError).toHaveBeenCalledOnce()
  })
})
