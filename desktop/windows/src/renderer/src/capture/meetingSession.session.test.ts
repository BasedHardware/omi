import { DatabaseSync } from 'node:sqlite'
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

import { startedBeforeWipe, USER_DATA_TABLES, wipeUserDataOn } from '../../../main/ipc/dbWipe'
import {
  KEPT_RECORDING_SCHEMA,
  keepUnsentRecordingsOn,
  restoreKeptRecordingsOn
} from '../../../main/ipc/keptRecordings'
import { buildListenEndpoint } from '../../../main/ipc/omiListen'
import { LAST_UID_KEY } from '../lib/authTeardown'
import { startMeetingSession, type MeetingSessionHandle } from './meetingSession'

const PAST_LAST_RETRY_MS = 10 * 60_000
const user = (uid: string): User => ({ uid, getIdToken: vi.fn(async () => `token-${uid}`) })

let lastUid: string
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
  lastUid = 'a'
  opened = []
  stoppedIds = []
  messages = new Set()
  commands = new Set()
  h.authListeners.clear()
  h.auth.currentUser = user('a')
  insertLocalConversation.mockClear()
  const captureEvents = new Set<(e: unknown) => void>()
  vi.stubGlobal('localStorage', { getItem: (key: string) => (key === LAST_UID_KEY ? lastUid : null) })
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

describe('the session expires in the middle of a meeting', () => {
  // Saving nothing here was wrong: the other side's text exists only on this computer, and
  // its data still belongs to the same account until another one signs in.
  let db: DatabaseSync
  const texts = (): unknown[] =>
    db.prepare('SELECT transcript FROM local_conversation').all().map((r) => r.transcript)
  const FIRST = expect.stringMatching(/^Meeting \(Zoom\)[^]*first[^]*second$/)

  beforeEach(() => {
    db = new DatabaseSync(':memory:')
    for (const t of USER_DATA_TABLES) {
      if (t !== 'local_conversation') db.exec(`CREATE TABLE ${t} (id TEXT)`)
    }
    db.exec(`CREATE TABLE local_conversation (id TEXT PRIMARY KEY, started_at INTEGER,
      transcript TEXT, kind TEXT NOT NULL DEFAULT 'recording', sync_state TEXT)`)
    db.exec(KEPT_RECORDING_SCHEMA)
    // As insertLocalConversation in db.ts does.
    insertLocalConversation.mockImplementation(async (row) => {
      const c = row as { id: string; startedAt: number; transcript: string }
      if (startedBeforeWipe(c)) return
      db.prepare(
        "INSERT INTO local_conversation (id, started_at, transcript, sync_state) VALUES (?, ?, ?, 'local_only')"
      ).run(c.id, c.startedAt, c.transcript)
    })
  })
  afterEach(() => {
    insertLocalConversation.mockImplementation(async () => {})
    db.close()
  })

  async function meeting(): Promise<MeetingSessionHandle> {
    const { session } = await started()
    say('first')
    await vi.advanceTimersByTimeAsync(1_000)
    say('second')
    return session
  }

  it.each([
    ['this window', (): void => signIn(null)],
    [
      'the main window',
      (): void => [...commands].forEach((fn) => fn({ type: 'auth-changed', uid: null }))
    ]
  ])('saves the other side once, when %s hears of it first', async (_, expire) => {
    const session = await meeting()
    const microphone = lanes('mic').at(-1)!
    expire()
    signIn(null)
    await session.stop()
    expect(texts()).toEqual([FIRST])
    // The person's own side is the server's conversation; its lane was closed in order.
    expect(microphone.clientConversationId).toBeTruthy()
    expect(stoppedIds).toContain(microphone.sessionId)
  })

  it('also when the meeting is stopped before anybody noticed', async () => {
    const session = await meeting()
    signIn(null, false)
    await session.stop()
    expect(texts()).toEqual([FIRST])
  })

  it('hides it from another account and gives it back to its owner', async () => {
    const session = await meeting()
    signIn(null)
    await session.stop()
    wipeUserDataOn(db, () => keepUnsentRecordingsOn(db as never, 'a'))
    restoreKeptRecordingsOn(db as never, 'b')
    expect(texts()).toEqual([])
    wipeUserDataOn(db, () => keepUnsentRecordingsOn(db as never, 'b'))
    restoreKeptRecordingsOn(db as never, 'a')
    expect(texts()).toEqual([FIRST])
  })

  it('saves nothing after a sign-out, which cleared the computer first', async () => {
    const session = await meeting()
    wipeUserDataOn(db)
    signIn(null)
    await session.stop()
    expect(texts()).toEqual([])
  })

  it('saves nothing once the data belongs to another account', async () => {
    const session = await meeting()
    lastUid = 'b'
    signIn(null)
    await session.stop()
    expect(insertLocalConversation).not.toHaveBeenCalled()
  })
})
