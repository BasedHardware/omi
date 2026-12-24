import { describe, it, expect, vi, beforeEach } from 'vitest'
import type { CaptureCommand, CaptureEvent, ListenMessage } from '../../../shared/types'

// omiListenClient now owns the transcript flow in the CALLING window but drives
// capture REMOTELY: it opens the listen session, sends audio-start to the capture
// window, reports connected only after both transport and source are ready, maps
// a routed audio-source-error to a fatal error, and tears down on stop.

vi.mock('./firebase', () => ({
  auth: { currentUser: { getIdToken: vi.fn(async () => 'test-token') } }
}))
vi.mock('./preferences', () => ({ getPreferences: () => ({ language: 'en' }) }))
// Node test env has no window.localStorage / WebCrypto subtle for the real hash.
vi.mock('./clientDevice', () => ({ getWindowsDeviceIdHash: vi.fn(async () => 'abcd1234') }))

const h = vi.hoisted(() => ({ trackEvent: vi.fn(), longBuffer: true }))
vi.mock('./analytics', () => ({ trackEvent: h.trackEvent }))
vi.mock('./longReconnectBuffer', () => ({
  longReconnectBufferEnabled: () => h.longBuffer,
  refreshLongReconnectBuffer: vi.fn(async () => {})
}))

import { startOmiListen } from './omiListenClient'

type Bridge = {
  listenStart: ReturnType<typeof vi.fn>
  listenStop: ReturnType<typeof vi.fn>
  captureCommand: ReturnType<typeof vi.fn>
  commands: CaptureCommand[]
  msgHandlers: Array<(m: ListenMessage) => void>
  evHandlers: Array<(e: CaptureEvent) => void>
}

let bridge: Bridge

function emitMsg(m: ListenMessage): void {
  for (const fn of [...bridge.msgHandlers]) fn(m)
}
function emitEvent(e: CaptureEvent): void {
  for (const fn of [...bridge.evHandlers]) fn(e)
}

function callbacks() {
  return {
    onConnected: vi.fn(),
    onSegments: vi.fn(),
    onEvent: vi.fn(),
    onError: vi.fn(),
    onClosed: vi.fn()
  }
}

beforeEach(() => {
  h.trackEvent.mockClear()
  h.longBuffer = true
  bridge = {
    listenStart: vi.fn(async () => {}),
    listenStop: vi.fn(async () => {}),
    captureCommand: vi.fn((c: CaptureCommand) => bridge.commands.push(c)),
    commands: [],
    msgHandlers: [],
    evHandlers: []
  }
  ;(globalThis as Record<string, unknown>).window = {
    omi: {
      listenStart: bridge.listenStart,
      listenStop: bridge.listenStop,
      listenFeed: vi.fn(),
      captureCommand: bridge.captureCommand,
      onListenMessage: (fn: (m: ListenMessage) => void) => {
        bridge.msgHandlers.push(fn)
        return () => (bridge.msgHandlers = bridge.msgHandlers.filter((x) => x !== fn))
      },
      onCaptureEvent: (fn: (e: CaptureEvent) => void) => {
        bridge.evHandlers.push(fn)
        return () => (bridge.evHandlers = bridge.evHandlers.filter((x) => x !== fn))
      }
    }
  }
})

function startedSessionId(): string {
  const args = bridge.listenStart.mock.calls[0][0] as { sessionId: string }
  return args.sessionId
}

describe('startOmiListen', () => {
  it('opens the session and asks the capture window to stream the source (VAD-gated)', async () => {
    await startOmiListen('mic', callbacks())
    expect(bridge.listenStart).toHaveBeenCalledTimes(1)
    const startArgs = bridge.listenStart.mock.calls[0][0]
    expect(startArgs).toMatchObject({
      source: 'mic',
      mode: 'conversation',
      token: 'test-token',
      language: 'en'
    })
    const audioStart = bridge.commands.find((c) => c.type === 'audio-start')
    expect(audioStart).toMatchObject({
      type: 'audio-start',
      source: 'mic',
      sessionId: startArgs.sessionId
    })
  })

  it('maps listen messages to callbacks', async () => {
    const cb = callbacks()
    await startOmiListen('mic', cb)
    const sessionId = startedSessionId()
    emitMsg({ sessionId, kind: 'connected' })
    emitEvent({ type: 'audio-source-ready', sessionId })
    emitMsg({
      sessionId,
      kind: 'segments',
      segments: [{ text: 'hi', is_user: true, start: 0, end: 1 }]
    })
    expect(cb.onConnected).toHaveBeenCalled()
    expect(cb.onSegments).toHaveBeenCalledWith([{ text: 'hi', is_user: true, start: 0, end: 1 }])
  })

  it('does not report connected until both the backend and audio source are ready', async () => {
    const cb = callbacks()
    await startOmiListen('system', cb)
    const sessionId = startedSessionId()

    emitMsg({ sessionId, kind: 'connected' })
    expect(cb.onConnected).not.toHaveBeenCalled()

    emitEvent({ type: 'audio-source-ready', sessionId })
    expect(cb.onConnected).toHaveBeenCalledOnce()

    emitEvent({ type: 'audio-source-ready', sessionId })
    expect(cb.onConnected).toHaveBeenCalledOnce()
  })

  it('a close AFTER connect calls onClosed; a close BEFORE connect is a fatal error', async () => {
    const cb = callbacks()
    await startOmiListen('mic', cb)
    const sessionId = startedSessionId()
    emitMsg({ sessionId, kind: 'connected' })
    emitEvent({ type: 'audio-source-ready', sessionId })
    emitMsg({ sessionId, kind: 'closed', code: 1000, reason: 'bye' })
    expect(cb.onClosed).toHaveBeenCalledWith(1000, 'bye')

    const cb2 = callbacks()
    await startOmiListen('system', cb2)
    const sid2 = (bridge.listenStart.mock.calls[1][0] as { sessionId: string }).sessionId
    emitMsg({ sessionId: sid2, kind: 'closed', code: 1006, reason: '' })
    expect(cb2.onError).toHaveBeenCalledWith(expect.any(Error), true)
    expect(cb2.onClosed).not.toHaveBeenCalled()
  })

  it('maps a routed audio-source-error to a fatal error', async () => {
    const cb = callbacks()
    await startOmiListen('mic', cb)
    const sessionId = startedSessionId()
    emitEvent({
      type: 'audio-source-error',
      sessionId,
      name: 'NotAllowedError',
      message: 'blocked'
    })
    expect(cb.onError).toHaveBeenCalledWith(expect.any(Error), true)
    expect((cb.onError.mock.calls[0][0] as Error).message).toBe('blocked')
    expect((cb.onError.mock.calls[0][0] as Error).name).toBe('NotAllowedError')
  })

  it('ignores messages/events for a different session', async () => {
    const cb = callbacks()
    await startOmiListen('mic', cb)
    emitMsg({ sessionId: 'other', kind: 'connected' })
    emitEvent({ type: 'audio-source-error', sessionId: 'other', name: 'X', message: 'y' })
    expect(cb.onConnected).not.toHaveBeenCalled()
    expect(cb.onError).not.toHaveBeenCalled()
  })

  it('re-issues audio-start when the capture window restarts (frozen-transcript regression)', async () => {
    await startOmiListen('mic', callbacks())
    const sessionId = startedSessionId()
    const startsBefore = bridge.commands.filter((c) => c.type === 'audio-start').length
    emitEvent({ type: 'capture-window-restarted' })
    const starts = bridge.commands.filter((c) => c.type === 'audio-start')
    expect(starts.length).toBe(startsBefore + 1)
    expect(starts[starts.length - 1]).toMatchObject({
      type: 'audio-start',
      sessionId,
      source: 'mic'
    })
  })

  it('does NOT re-issue audio-start after stop()', async () => {
    const session = await startOmiListen('mic', callbacks())
    session.stop()
    const startsBefore = bridge.commands.filter((c) => c.type === 'audio-start').length
    emitEvent({ type: 'capture-window-restarted' })
    expect(bridge.commands.filter((c) => c.type === 'audio-start').length).toBe(startsBefore)
  })

  it('stop() tears down: audio-stop, listenStop, and no further callbacks', async () => {
    const cb = callbacks()
    const handle = await startOmiListen('mic', cb)
    const sessionId = startedSessionId()
    handle.stop()
    expect(bridge.commands.some((c) => c.type === 'audio-stop' && c.sessionId === sessionId)).toBe(
      true
    )
    expect(bridge.listenStop).toHaveBeenCalledWith(sessionId)
    // Unsubscribed — a late message must not reach the callbacks.
    emitMsg({ sessionId, kind: 'segments', segments: [] })
    expect(cb.onSegments).not.toHaveBeenCalled()
  })
})

describe('startOmiListen reconnect buffer', () => {
  it.each([true, false])('passes the switch to the main process (enabled=%s)', async (enabled) => {
    h.longBuffer = enabled
    const handle = await startOmiListen('mic', callbacks())
    expect(bridge.listenStart.mock.calls[0][0].longReconnectBuffer).toBe(enabled)
    h.longBuffer = !enabled // a later refresh does not change an open session
    expect(handle.longReconnectBuffer).toBe(enabled)
    handle.stop()
  })

  it('reports a completed replay, audio dropped at the limit, and audio lost on stop', async () => {
    const handle = await startOmiListen('mic', callbacks())
    const sessionId = startedSessionId()
    emitMsg({ sessionId, kind: 'replayed', replayedSeconds: 180, droppedSeconds: 0 })
    emitMsg({ sessionId, kind: 'replayed', replayedSeconds: 360, droppedSeconds: 12 })
    bridge.listenStop.mockResolvedValueOnce(7)
    handle.stop()
    await Promise.resolve()
    const base = { component: 'stt_live_session', from: 'live' }
    expect(h.trackEvent.mock.calls).toEqual([
      [
        'fallback_triggered',
        {
          ...base,
          to: 'replay',
          reason: 'offline',
          outcome: 'recovered',
          replayed_seconds: 180,
          dropped_seconds: 0
        }
      ],
      [
        'fallback_triggered',
        {
          ...base,
          to: 'none',
          reason: 'buffer_full',
          outcome: 'degraded',
          replayed_seconds: 360,
          dropped_seconds: 12
        }
      ],
      [
        'fallback_triggered',
        {
          ...base,
          to: 'none',
          reason: 'session_stopped',
          outcome: 'degraded',
          dropped_seconds: 7
        }
      ]
    ])
  })
})

describe('startOmiListen reconnect (WIN-AUDIO-002)', () => {
  it('reopens the same session without restarting capture, and reports connected again', async () => {
    const cb = callbacks()
    const handle = await startOmiListen('mic', cb, 'conversation', 'conv-xyz')
    const sessionId = startedSessionId()
    emitMsg({ sessionId, kind: 'connected' })
    emitEvent({ type: 'audio-source-ready', sessionId })
    expect(cb.onConnected).toHaveBeenCalledOnce()
    const commandsBefore = bridge.commands.length

    await handle.reconnect()

    expect(bridge.listenStart).toHaveBeenCalledTimes(2)
    expect(bridge.listenStart.mock.calls[1][0]).toMatchObject({
      sessionId,
      token: 'test-token',
      mode: 'conversation',
      clientConversationId: 'conv-xyz'
    })
    expect(bridge.commands.slice(commandsBefore)).toEqual([])
    expect(bridge.listenStop).not.toHaveBeenCalled()

    emitMsg({ sessionId, kind: 'connected' })
    expect(cb.onConnected).toHaveBeenCalledTimes(2)
    handle.stop()
  })

  it('does not reopen a stopped session when the reconnect token arrives late', async () => {
    const cb = callbacks()
    const handle = await startOmiListen('mic', cb)
    const sessionId = startedSessionId()
    emitMsg({ sessionId, kind: 'connected' })
    emitEvent({ type: 'audio-source-ready', sessionId })
    emitMsg({ sessionId, kind: 'closed', code: 1006, reason: 'offline' })

    const reconnect = handle.reconnect()
    handle.stop()
    await reconnect

    expect(bridge.listenStop).toHaveBeenCalledWith(sessionId)
    expect(bridge.listenStart).toHaveBeenCalledOnce()
    expect(cb.onError).not.toHaveBeenCalled()
  })

  it('a failed reopen is a fatal onError', async () => {
    const cb = callbacks()
    const handle = await startOmiListen('mic', cb)
    bridge.listenStart.mockRejectedValueOnce(new Error('ipc down'))
    await handle.reconnect()
    expect(cb.onError).toHaveBeenCalledWith(expect.objectContaining({ message: 'ipc down' }), true)
    handle.stop()
  })
})

it('coalesces quota notices and cancels the capacity check on stop', async () => {
  vi.useFakeTimers()
  try {
    const cb = callbacks()
    const handle = await startOmiListen('mic', cb)
    const sessionId = startedSessionId()
    emitMsg({ sessionId, kind: 'storage-paused' })
    emitMsg({ sessionId, kind: 'storage-paused' })
    await handle.reconnect()
    await vi.advanceTimersByTimeAsync(299999)
    expect(bridge.listenStart).toHaveBeenCalledTimes(1)
    expect(cb.onClosed).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(bridge.listenStart).toHaveBeenCalledTimes(2)
    emitMsg({ sessionId, kind: 'storage-paused' })
    handle.stop()
    await vi.advanceTimersByTimeAsync(300000)
    expect(bridge.listenStart).toHaveBeenCalledTimes(2)
  } finally {
    vi.useRealTimers()
  }
})

it('surfaces recovery initialization failure before starting a capture source', async () => {
  bridge.listenStart.mockRejectedValueOnce(new Error('IPC: ListenRecoveryError'))
  await expect(startOmiListen('mic', callbacks())).rejects.toMatchObject({
    name: 'ListenRecoveryError'
  })
  expect(bridge.commands).toEqual([])
})
