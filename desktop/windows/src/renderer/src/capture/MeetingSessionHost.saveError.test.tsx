// @vitest-environment jsdom
/// <reference types="electron-vite/node" />
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  CaptureCommand,
  CaptureEvent,
  LocalConversation,
  TranscriptLine
} from '../../../shared/types'

// What a person sees when a meeting's text cannot be saved: the real monitor, notice window,
// capture host, meeting session and card, over a real database that is full.
const { DatabaseSync } = process.getBuiltinModule('node:sqlite')

const h = vi.hoisted(() => ({
  toast: { visible: false, listener: null as null | ((payload: unknown) => void) },
  captureEvent: null as null | ((e: unknown) => void),
  speak: [] as ((line: TranscriptLine) => void)[],
  connecting: null as null | Promise<void>,
  auth: { currentUser: { uid: 'a' } as { uid: string } | null },
  signedOut: new Set<(user: null) => void>()
}))
vi.mock('electron', () => ({
  app: { getPath: () => '/nowhere' },
  screen: { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1920, height: 1080 } }) },
  BrowserWindow: class {
    webContents = {
      isLoading: () => false,
      send: (channel: string, p: unknown) => channel === 'meeting:toast' && h.toast.listener?.(p)
    }
    isDestroyed = (): boolean => false
    isVisible = (): boolean => h.toast.visible
    showInactive = (): void => void (h.toast.visible = true)
    hide = (): void => void (h.toast.visible = false)
    setAlwaysOnTop = vi.fn()
    setBounds = vi.fn()
    loadFile = vi.fn()
    on = vi.fn()
  }
}))
vi.mock('@electron-toolkit/utils', () => ({ is: { dev: false } }))
vi.mock('../../../../resources/icon.png?asset', () => ({ default: 'icon.png' }))
vi.mock('../../../main/rendererServer', () => ({ rendererBaseUrl: () => null }))
vi.mock('../../../main/meeting/processSnapshot', () => ({ listProcessNames: () => [] }))
vi.mock('../../../main/meeting/micConsentStore', () => ({
  readMicCaptureEntries: () => [],
  watchMicConsentStore: () => ({ stop: () => {} })
}))
vi.mock('../../../main/usage/nativeForeground', () => ({
  getForegroundExePath: () => null,
  getForegroundWindowTitle: () => null,
  subscribeForegroundChange: () => () => {}
}))
vi.mock('../../../main/ipc/captureBridge', () => ({
  onCaptureEventInMain: (cb: (e: unknown) => void) => {
    h.captureEvent = cb
    return () => (h.captureEvent = null)
  }
}))
vi.mock('../../../main/appSettings', () => ({
  getAppSettings: () => ({
    meeting: { mode: 'auto', perApp: {}, endGraceMinutes: 1, firstRunToastShown: true }
  }),
  setAppSettings: vi.fn()
}))
vi.mock('../lib/firebase', () => ({
  auth: h.auth,
  onAuthStateChanged: (_: unknown, listener: (user: null) => void) => {
    h.signedOut.add(listener)
    return () => h.signedOut.delete(listener)
  }
}))
vi.mock('../lib/ownerGuard', () => ({
  captureOwner: () => {
    const uid = h.auth.currentUser?.uid
    return () => h.auth.currentUser?.uid === uid
  }
}))
vi.mock('../lib/transcriptionClient', () => ({
  LISTEN_CLOSED_ERROR: 'closed',
  LISTEN_TRANSPORT_ERROR: 'transport',
  startTranscription: async (source: string, on: { onLine: (line: TranscriptLine) => void }) => {
    if (source === 'system') h.speak.push(on.onLine)
    await h.connecting
    return { stop: () => {}, reconnect: () => {} }
  }
}))
vi.mock('./liveMicSession', () => ({
  getLiveMicSessionHealth: () => 'inactive',
  holdLiveMicResume: () => () => {},
  waitForLiveMicSessionReady: async () => true,
  onLiveMicSessionHealth: () => () => {}
}))

import {
  meetingDebug,
  meetingToastAction,
  startMeetingMonitor,
  stopMeetingMonitor
} from '../../../main/meeting/meetingMonitor'
import { hideInsightToast } from '../../../main/insight/toastWindow'
import {
  getLocalDataId,
  handLocalDataTo,
  startNewLocalData,
  takesRecording
} from '../../../main/rewind/rewindAccount'
import { InsightToast } from '../components/insight/InsightToast'
import { MeetingSessionHost } from './MeetingSessionHost'

const NOTICE_MS = 8_000
let db: InstanceType<typeof DatabaseSync>
let commands: CaptureCommand[]
let release: null | (() => void)
const platform = Object.getOwnPropertyDescriptor(process, 'platform')!

const rows = (): number =>
  (db.prepare('SELECT COUNT(*) AS n FROM local_conversation').get() as { n: number }).n
const fillDisk = (): void => {
  const { page_count } = db.prepare('PRAGMA page_count').get() as { page_count: number }
  db.exec(`PRAGMA max_page_count = ${page_count}`)
}
const pass = (ms: number): Promise<void> =>
  act(async () => void (await vi.advanceTimersByTimeAsync(ms)))
const card = (): string | null =>
  h.toast.visible ? (document.querySelector('.insight-headline')?.textContent ?? null) : null

async function join(name: string): Promise<void> {
  const agreed = { id: name, name, exe: name, via: 'process' as const, tier2Key: name }
  await act(async () => meetingDebug().inject({ candidate: true, agreed, tier2Ids: [name] }))
  await pass(100)
}
const currentId = (): string =>
  (commands.at(-1) as Extract<CaptureCommand, { type: 'meeting-capture-start' }>).meetingId
const talk = (): void => h.speak.at(-1)!({ text: 'word '.repeat(4_000) } as TranscriptLine)
async function leave(): Promise<void> {
  await act(async () => meetingDebug().inject({ candidate: false, agreed: null, tier2Ids: [] }))
  await pass(100)
}

beforeEach(async () => {
  vi.useFakeTimers()
  vi.spyOn(console, 'log').mockImplementation(() => {})
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  Object.defineProperty(process, 'platform', { ...platform, value: 'win32' })
  db = new DatabaseSync(':memory:')
  db.exec('CREATE TABLE local_conversation (id TEXT, transcript TEXT)')
  h.auth.currentUser = { uid: 'a' }
  startNewLocalData()
  handLocalDataTo('a')
  h.speak = []
  h.connecting = null
  commands = []
  release = null
  const hosts = new Set<(c: CaptureCommand) => void>()
  Object.defineProperty(window, 'omi', {
    configurable: true,
    value: {
      captureEmit: (e: CaptureEvent) => h.captureEvent?.(e),
      onCaptureCommand: (fn: (c: CaptureCommand) => void) => {
        hosts.add(fn)
        return () => hosts.delete(fn)
      },
      localDataId: async () => getLocalDataId(),
      insertLocalConversation: async (c: LocalConversation, startedIn: number, owner: string) => {
        if (release) await new Promise<void>((r) => (release = r))
        if (!takesRecording(startedIn, owner)) return
        db.prepare('INSERT INTO local_conversation VALUES (?, ?)').run(c.id, c.transcript)
      },
      notifyConversationsChanged: vi.fn(),
      onInsightShow: () => () => {},
      onWhatsNewToast: () => () => {},
      onMeetingToast: (fn: (p: unknown) => void) => {
        h.toast.listener = fn
        return () => (h.toast.listener = null)
      },
      insightHoverStart: vi.fn(),
      insightHoverEnd: vi.fn(),
      meetingAction: meetingToastAction
    }
  })
  render(
    <>
      <MeetingSessionHost />
      <InsightToast />
    </>
  )
  const wc = {
    id: 1,
    isDestroyed: () => false,
    send: (_: string, { cmd }: { cmd: CaptureCommand }) => {
      commands.push(cmd)
      hosts.forEach((fn) => fn(cmd))
    }
  }
  startMeetingMonitor({ getCaptureWc: () => wc as never })
  meetingDebug().override({ debounceMs: 0, endGraceMs: 0 })
})
afterEach(() => {
  stopMeetingMonitor()
  hideInsightToast()
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
  Object.defineProperty(process, 'platform', platform)
})

describe('a meeting whose text cannot be saved', () => {
  it('says so after the meeting has ended by itself', async () => {
    await join('Zoom')
    expect(card()).toBe('Omi is capturing — Zoom')
    talk()
    fillDisk()
    await leave()
    expect(rows()).toBe(0)
    expect(card()).toBe("Capture couldn't be saved — Zoom")
    fireEvent.click(screen.getByText('Dismiss'))
    expect(card()).toBeNull()
  })

  it('says so after its session expired and the meeting ended meanwhile', async () => {
    await join('Zoom')
    talk()
    fillDisk()
    release = () => {}
    h.auth.currentUser = null
    await act(async () => [...h.signedOut].forEach((fn) => fn(null)))
    await leave()
    expect(card()).toBeNull()
    await act(async () => release!())
    await pass(100)
    expect(card()).toBe("Capture couldn't be saved — Zoom")
  })

  it('waits for the card of the next meeting, and leaves its capture alone', async () => {
    await join('Zoom')
    talk()
    fillDisk()
    release = () => {}
    await leave()
    await join('Teams')
    await act(async () => release!())
    await pass(100)
    expect(card()).toBe('Omi is capturing — Teams')
    await pass(NOTICE_MS + 1_000)
    expect(card()).toBe("Capture couldn't be saved — Zoom")
    fireEvent.click(screen.getByText('Dismiss'))
    expect(card()).toBeNull()
    expect(meetingDebug().capturing()).toBe(true)
    expect(commands.map((c) => c.type)).toEqual([
      'meeting-capture-start',
      'meeting-capture-stop',
      'meeting-capture-start'
    ])
  })

  it('says so after Stop and a new start in the same meeting', async () => {
    await join('Zoom')
    talk()
    fillDisk()
    release = () => {}
    await act(async () => meetingToastAction(currentId(), 'stop'))
    await act(async () => meetingToastAction(currentId(), 'start'))
    await act(async () => release!())
    await pass(100)
    expect(card()).toBe('Omi is capturing — Zoom')
    await pass(NOTICE_MS + 1_000)
    expect(card()).toBe("Capture couldn't be saved — Zoom")
    expect(meetingDebug().capturing()).toBe(true)
  })

  it('keeps its card when the meeting ends later, and brings it back after another one', async () => {
    await join('Zoom')
    talk()
    fillDisk()
    await act(async () => meetingToastAction(currentId(), 'stop'))
    await pass(100)
    await leave()
    expect(card()).toBe("Capture couldn't be saved — Zoom")
    await join('Teams')
    expect(card()).toBe('Omi is capturing — Teams')
    await pass(NOTICE_MS + 1_000)
    expect(card()).toBe("Capture couldn't be saved — Zoom")
    await pass(31_000)
    expect(card()).toBeNull()
    await pass(60_000)
    expect(card()).toBeNull()
  })

  it('names every meeting that was lost, one after the other', async () => {
    fillDisk()
    for (const name of ['Zoom', 'Teams']) {
      await join(name)
      talk()
      await leave()
    }
    await pass(1_000)
    expect(card()).toBe("Capture couldn't be saved — Zoom")
    fireEvent.click(screen.getByText('Dismiss'))
    await pass(1_000)
    expect(card()).toBe("Capture couldn't be saved — Teams")
    // Dismissed a moment before the next card: it has been seen, and does not come again.
    fireEvent.click(screen.getByText('Dismiss'))
    await join('Webex')
    await leave()
    await pass(1_000)
    expect(card()).toBeNull()
  })

  it('shows nothing when it was saved, or when Omi is closing', async () => {
    await join('Zoom')
    talk()
    await leave()
    expect(rows()).toBe(1)
    expect(card()).toBeNull()

    await join('Zoom')
    talk()
    fillDisk()
    release = () => {}
    await leave()
    await join('Teams')
    await act(async () => release!())
    await act(async () => stopMeetingMonitor())
    await act(async () => hideInsightToast())
    await pass(60_000)
    expect(card()).toBeNull()
  })
})

describe('the notices of a session that is over', () => {
  const STOPPED = 'Capture stopped — Zoom'
  const LOST = "Capture couldn't be saved — Zoom"
  const expire = async (): Promise<void> => {
    h.auth.currentUser = null
    await act(async () => [...h.signedOut].forEach((fn) => fn(null)))
    await pass(100)
  }
  const next = async (uid: string): Promise<void> => {
    h.auth.currentUser = { uid }
    await act(async () => startNewLocalData())
    await act(async () => handLocalDataTo(uid))
  }

  const nothingComes = async (): Promise<void> => {
    for (let s = 0; s < 45; s++) {
      expect(card()).toBeNull()
      await pass(1_000)
    }
  }

  it('go with a clearing: the one on screen and the one that waits', async () => {
    await join('Zoom')
    talk()
    fillDisk()
    await expire()
    expect(card()).toBe(STOPPED)
    await act(async () => startNewLocalData())
    expect(card()).toBeNull()
    await act(async () => handLocalDataTo('b'))
    await nothingComes()
  })

  it('go with a clearing when the lost text is already on screen', async () => {
    await join('Zoom')
    talk()
    fillDisk()
    await leave()
    expect(card()).toBe(LOST)
    await next('b')
    await nothingComes()
  })

  it('do not come when the save fails after the clearing', async () => {
    await join('Zoom')
    talk()
    fillDisk()
    release = () => {}
    await leave()
    await next('b')
    await act(async () => release!())
    await nothingComes()
  })

  it('stay for the same account when it signs in again', async () => {
    await join('Zoom')
    talk()
    fillDisk()
    await expire()
    h.auth.currentUser = { uid: 'a' }
    await act(async () => handLocalDataTo('a'))
    expect(card()).toBe(STOPPED)
    await pass(31_000)
    expect(card()).toBe(LOST)
  })

  it('a running capture ends with a clearing, without a notice', async () => {
    await join('Zoom')
    talk()
    await act(async () => startNewLocalData())
    expect(meetingDebug().capturing()).toBe(false)
    expect(commands.at(-1)!.type).toBe('meeting-capture-stop')
    await nothingComes()
    expect(rows()).toBe(0)
  })

  it('a capture that began after the clearing ends once the data has another owner', async () => {
    await act(async () => startNewLocalData())
    await join('Zoom')
    talk()
    expect(card()).toBe('Omi is capturing — Zoom')
    await act(async () => handLocalDataTo('b'))
    expect(card()).toBeNull()
    expect(meetingDebug().capturing()).toBe(false)
    await nothingComes()
    expect(rows()).toBe(0)
  })

  it('and so does its notice when it had stopped before', async () => {
    await act(async () => startNewLocalData())
    await join('Zoom')
    await expire()
    expect(card()).toBe(STOPPED)
    await act(async () => handLocalDataTo('b'))
    await nothingComes()
  })

  it('and also when its first report comes only then', async () => {
    let connected = (): void => {}
    h.connecting = new Promise((r) => (connected = r))
    await act(async () => startNewLocalData())
    await join('Zoom')
    await act(async () => handLocalDataTo('b'))
    expect(meetingDebug().capturing()).toBe(true)
    await act(async () => connected())
    await pass(100)
    expect(meetingDebug().capturing()).toBe(false)
    await nothingComes()
  })

  it('a report that names no account shows no lost text', async () => {
    h.auth.currentUser = null
    h.connecting = new Promise(() => {})
    await join('Zoom')
    const { meetingId, attemptId } = commands.at(-1) as Extract<
      CaptureCommand,
      { type: 'meeting-capture-start' }
    >
    await leave()
    const type = 'meeting-capture-status'
    await act(async () =>
      h.captureEvent!({ type, meetingId, attemptId, status: 'save-error', message: 'x' })
    )
    await nothingComes()
  })

  it('a text lost before the account was known is told once it is', async () => {
    await act(async () => startNewLocalData())
    await join('Zoom')
    talk()
    await leave()
    expect(card()).toBeNull()
    await act(async () => handLocalDataTo('a'))
    expect(card()).toBe(LOST)
  })

  it('and never when it turns out to be another one', async () => {
    await act(async () => startNewLocalData())
    await join('Zoom')
    talk()
    await leave()
    await act(async () => handLocalDataTo('b'))
    await nothingComes()
  })

  it('the question about a meeting that is still running stays', async () => {
    meetingDebug().override({ debounceMs: 0, endGraceMs: 0, mode: 'ask' })
    await join('Zoom')
    const asked = card()
    expect(asked).toContain('Zoom')
    await next('b')
    expect(card()).toBe(asked)
  })
})
