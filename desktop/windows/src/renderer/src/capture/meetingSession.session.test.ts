import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  CaptureCommand,
  ListenMessage,
  ListenStartArgs,
  LocalConversation
} from '../../../shared/types'

// A whole meeting over the real transcription client: only the bridge, the sign-in state and
// the always-on microphone are fakes.
type User = { uid: string; getIdToken: () => Promise<string> }
const h = vi.hoisted(() => ({
  auth: { currentUser: null as User | null },
  authListeners: new Set<(user: User | null) => void>()
}))
vi.mock('../lib/firebase', () => ({
  auth: h.auth,
  onAuthStateChanged: (_: unknown, listener: (user: User | null) => void) => {
    h.authListeners.add(listener)
    return () => h.authListeners.delete(listener)
  }
}))
vi.mock('../lib/preferences', () => ({ getPreferences: () => ({ language: 'en' }) }))
vi.mock('../lib/clientDevice', () => ({ getWindowsDeviceIdHash: async () => 'device' }))
vi.mock('../lib/analytics', () => ({ trackEvent: vi.fn() }))
vi.mock('../lib/longReconnectBuffer', () => ({
  longReconnectBufferEnabled: () => false,
  refreshLongReconnectBuffer: async () => {}
}))
vi.mock('./liveMicSession', () => ({
  getLiveMicSessionHealth: () => 'inactive',
  holdLiveMicResume: () => () => {},
  waitForLiveMicSessionReady: async () => true,
  onLiveMicSessionHealth: () => () => {}
}))

import { buildListenEndpoint } from '../../../main/ipc/omiListen'
import {
  getLocalDataId,
  handLocalDataTo,
  startNewLocalData,
  takesRecording
} from '../../../main/rewind/rewindAccount'
import { LAST_UID_KEY } from '../lib/authTeardown'
import { startMeetingSession, type MeetingSessionHandle } from './meetingSession'

const PAST_LAST_RETRY_MS = 10 * 60_000
const user = (uid: string): User => ({ uid, getIdToken: vi.fn(async () => `token-${uid}`) })

let opened: ListenStartArgs[]
let stoppedIds: string[]
let messages: Set<(m: ListenMessage) => void>
let commands: Set<(c: CaptureCommand) => void>
// The real rule of the main process: saved only into the local data that was named.
const saved: LocalConversation[] = []
const insertLocalConversation = vi.fn(
  async (c: LocalConversation, startedIn: number, owner: string): Promise<boolean> => {
    const taken = takesRecording(startedIn, owner)
    if (taken) saved.push(c)
    return taken
  }
)
const localDataId = vi.fn(async () => getLocalDataId())

const emit = (m: ListenMessage): void => [...messages].forEach((fn) => fn(m))
const lanes = (source: 'mic' | 'system'): ListenStartArgs[] =>
  opened.filter((args) => args.source === source)
const drop = (source: 'mic' | 'system'): void =>
  emit({ sessionId: lanes(source).at(-1)!.sessionId, kind: 'closed', code: 1006, reason: '' })
const say = (text: string): void =>
  emit({
    sessionId: lanes('system').at(-1)!.sessionId,
    kind: 'segments',
    segments: [{ text, is_user: false, start: 0, end: 1 }]
  })

function signIn(next: User | null, tellMeeting = true): void {
  h.auth.currentUser = next
  if (tellMeeting) [...h.authListeners].forEach((fn) => fn(next))
}

async function start(): Promise<{
  onError: ReturnType<typeof vi.fn>
  session: MeetingSessionHandle
}> {
  const onError = vi.fn()
  const session = await startMeetingSession({ appName: 'Zoom', onError })
  return { onError, session }
}

beforeEach(() => {
  vi.useFakeTimers()
  opened = []
  stoppedIds = []
  messages = new Set()
  commands = new Set()
  h.authListeners.clear()
  h.auth.currentUser = user('a')
  insertLocalConversation.mockClear()
  saved.length = 0
  startNewLocalData()
  handLocalDataTo('a')
  const captureEvents = new Set<(e: unknown) => void>()
  vi.stubGlobal('localStorage', { getItem: (key: string) => (key === LAST_UID_KEY ? 'a' : null) })
  vi.stubGlobal('window', {
    omi: {
      insertLocalConversation,
      localDataId,
      notifyConversationsChanged: vi.fn(),
      listenStart: vi.fn(async (args: ListenStartArgs) => {
        opened.push(args)
        setTimeout(() => {
          emit({ sessionId: args.sessionId, kind: 'connected' })
          captureEvents.forEach((fn) =>
            fn({ type: 'audio-source-ready', sessionId: args.sessionId })
          )
        }, 0)
      }),
      listenStop: vi.fn(async (sessionId: string) => {
        stoppedIds.push(sessionId)
        return 0
      }),
      captureCommand: vi.fn(),
      onListenMessage: (fn: (m: ListenMessage) => void) => {
        messages.add(fn)
        return () => messages.delete(fn)
      },
      onCaptureEvent: (fn: (e: unknown) => void) => {
        captureEvents.add(fn)
        return () => captureEvents.delete(fn)
      },
      onCaptureCommand: (fn: (c: CaptureCommand) => void) => {
        commands.add(fn)
        return () => commands.delete(fn)
      }
    }
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function started(): Promise<Awaited<ReturnType<typeof start>>> {
  const starting = start()
  await vi.advanceTimersByTimeAsync(10)
  return starting
}

it('names one conversation for the microphone on every reconnect', async () => {
  const { session } = await started()
  for (let i = 0; i < 3; i++) {
    drop('mic')
    await vi.advanceTimersByTimeAsync(40_000)
  }
  const ids = lanes('mic').map(({ mode, language, clientConversationId }) =>
    new URL(buildListenEndpoint(mode!, language!, clientConversationId)).searchParams.get(
      'client_conversation_id'
    )
  )
  expect(ids).toHaveLength(4)
  expect(ids[0]).toMatch(/^[0-9a-f-]{36}$/)
  expect(new Set(ids).size).toBe(1)
  await session.stop()

  const next = await started()
  expect(lanes('mic').at(-1)!.clientConversationId).not.toBe(ids[0])
  await next.session.stop()
})

describe('a meeting ends with its session', () => {
  it.each([
    ['another account', (): void => signIn(user('b'))],
    [
      'a sign-out',
      (): void => {
        startNewLocalData()
        signIn(null)
      }
    ],
    [
      'the word of the main window',
      (): void => [...commands].forEach((fn) => fn({ type: 'auth-changed', uid: 'b' }))
    ]
  ])('during a reconnect pause, after %s', async (_, change) => {
    const { onError, session } = await started()
    say('first')
    drop('mic')
    drop('system')
    change()
    expect(onError).toHaveBeenCalledOnce()
    expect(stoppedIds).toEqual(expect.arrayContaining(opened.map((lane) => lane.sessionId)))
    await vi.advanceTimersByTimeAsync(PAST_LAST_RETRY_MS)
    expect(opened).toHaveLength(2)
    await session.stop()
    expect(saved).toEqual([])
    expect(h.authListeners.size + commands.size).toBe(0)
  })

  it.each(['mic', 'system'] as const)('while the %s lane waits for a token', async (source) => {
    const { session } = await started()
    let answer = (_: string): void => {}
    vi.mocked(h.auth.currentUser!.getIdToken).mockImplementation(
      () => new Promise((resolve) => (answer = resolve))
    )
    drop(source)
    await vi.advanceTimersByTimeAsync(5_000)
    signIn(user('b'), false)
    answer('late')
    await vi.advanceTimersByTimeAsync(10)
    expect(opened).toHaveLength(2)
    await session.stop()
  })

  it('and is not saved for another account', async () => {
    const { session } = await started()
    say('first')
    signIn(user('b'), false)
    await session.stop()
    expect(insertLocalConversation).not.toHaveBeenCalled()
  })

  it('but goes on when the same account is reported again', async () => {
    const { onError, session } = await started()
    say('first')
    signIn(user('a'))
    commands.forEach((fn) => fn({ type: 'auth-changed', uid: 'a' }))
    await session.stop()
    expect(onError).not.toHaveBeenCalled()
    expect(insertLocalConversation).toHaveBeenCalledOnce()
  })
})

describe('what the others said when the session expires', () => {
  const expired = async (): Promise<Awaited<ReturnType<typeof start>>> => {
    const meeting = await started()
    say('first')
    signIn(null)
    return meeting
  }

  it('is saved once, for the account that recorded it', async () => {
    const { session } = await expired()
    await vi.advanceTimersByTimeAsync(10)
    await session.stop()
    expect(saved.map((c) => c.transcript)).toEqual(['Meeting (Zoom)\n\nfirst'])
    expect(window.omi.notifyConversationsChanged).toHaveBeenCalledOnce()
  })

  it('is saved in order and with the times of the meeting', async () => {
    const begin = Date.now()
    const { session } = await started()
    say('first')
    await vi.advanceTimersByTimeAsync(30_000)
    say('second')
    const end = Date.now()
    signIn(null)
    await vi.advanceTimersByTimeAsync(5_000)
    await session.stop()
    expect(saved).toMatchObject([
      { transcript: 'Meeting (Zoom)\n\nfirst\nsecond', startedAt: begin, endedAt: end }
    ])
  })

  it('is saved when the meeting ends before this window hears of it', async () => {
    const { session } = await started()
    say('first')
    signIn(null, false)
    await session.stop()
    expect(saved).toHaveLength(1)
  })

  it('is saved when the meeting began before the account was open', async () => {
    startNewLocalData()
    const { session } = await started()
    say('while opening')
    handLocalDataTo('a')
    say('after')
    signIn(null)
    await session.stop()
    expect(saved.map((c) => c.transcript)).toEqual(['Meeting (Zoom)\n\nwhile opening\nafter'])
  })

  it('holds the end of the meeting until it is saved', async () => {
    let written = (_: boolean): void => {}
    insertLocalConversation.mockImplementationOnce(() => new Promise((r) => (written = r)))
    const { session } = await expired()
    const ended = vi.fn()
    void session.stop().then(ended)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(ended).not.toHaveBeenCalled()
    written(true)
    await vi.advanceTimersByTimeAsync(0)
    expect(ended).toHaveBeenCalledOnce()
    expect(insertLocalConversation).toHaveBeenCalledOnce()
  })

  it('is reported at the end when it could not be saved', async () => {
    insertLocalConversation.mockRejectedValueOnce(new Error('disk full'))
    const { session } = await expired()
    await vi.advanceTimersByTimeAsync(10)
    await expect(session.stop()).rejects.toThrow('disk full')
    expect(insertLocalConversation).toHaveBeenCalledOnce()
  })

  it.each([
    ['the account was never open', (): void => startNewLocalData()],
    [
      'the local data has no name',
      (): void => void localDataId.mockRejectedValueOnce(new Error('gone'))
    ]
  ])('is reported at the end when %s', async (_, before) => {
    before()
    const { session } = await expired()
    await vi.advanceTimersByTimeAsync(10)
    await expect(session.stop()).rejects.toThrow()
    expect(saved).toEqual([])
  })

  it.each(['switch', 'sign-out'])('is not saved once a %s has started', async () => {
    const { session } = await started()
    say('first')
    startNewLocalData()
    vi.setSystemTime(0) // the time plays no part in it
    signIn(null)
    await vi.advanceTimersByTimeAsync(10)
    handLocalDataTo('b')
    await session.stop()
    expect(insertLocalConversation).toHaveBeenCalledOnce()
    expect(saved).toEqual([])
    expect(window.omi.notifyConversationsChanged).not.toHaveBeenCalled()
  })

  it.each([
    [
      'the local data has no name',
      (): void => void localDataId.mockRejectedValueOnce(new Error('gone'))
    ],
    ['the account is not open yet', (): void => startNewLocalData()]
  ])('a normal end is reported, not saved, when %s', async (_, before) => {
    before()
    const { session } = await started()
    say('first')
    await expect(session.stop()).rejects.toThrow()
    expect(saved).toEqual([])
  })

  it('a meeting that began after a clearing is not saved once the data has another owner', async () => {
    startNewLocalData()
    const { session } = await started()
    say('first')
    handLocalDataTo('b')
    await expect(session.stop()).rejects.toThrow('not ready')
    expect(saved).toEqual([])
  })

  it('a normal end is not saved into local data that was cleared meanwhile', async () => {
    const { session } = await started()
    say('first')
    startNewLocalData()
    await session.stop()
    expect(saved).toEqual([])
  })

  it('leaves no empty row', async () => {
    await started()
    signIn(null)
    await vi.advanceTimersByTimeAsync(10)
    expect(insertLocalConversation).not.toHaveBeenCalled()
  })
})
