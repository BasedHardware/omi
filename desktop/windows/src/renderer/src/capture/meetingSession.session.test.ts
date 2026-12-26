import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CaptureCommand, ListenMessage, ListenStartArgs } from '../../../shared/types'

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
import { LAST_UID_KEY } from '../lib/authTeardown'
import { startMeetingSession, type MeetingSessionHandle } from './meetingSession'

const PAST_LAST_RETRY_MS = 10 * 60_000
const user = (uid: string): User => ({ uid, getIdToken: vi.fn(async () => `token-${uid}`) })

let opened: ListenStartArgs[]
let stoppedIds: string[]
let messages: Set<(m: ListenMessage) => void>
let commands: Set<(c: CaptureCommand) => void>
const insertLocalConversation = vi.fn(async (_: unknown): Promise<void> => {})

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
  const captureEvents = new Set<(e: unknown) => void>()
  vi.stubGlobal('localStorage', { getItem: (key: string) => (key === LAST_UID_KEY ? 'a' : null) })
  vi.stubGlobal('window', {
    omi: {
      insertLocalConversation,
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
    ['a sign-out', (): void => signIn(null)],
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
    expect(insertLocalConversation).not.toHaveBeenCalled()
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
