import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

// Live audio across a long /v4/listen outage: held in memory up to a byte limit,
// replayed once, in order and paced, ahead of live audio.

const h = vi.hoisted(() => {
  type Listener = (...args: unknown[]) => void
  type SendCb = (err?: Error) => void
  class FakeWebSocket {
    static CONNECTING = 0
    static OPEN = 1
    static CLOSING = 2
    static CLOSED = 3
    static instances: FakeWebSocket[] = []
    readyState = FakeWebSocket.CONNECTING
    binaryType = ''
    bufferedAmount = 0
    sent: Buffer[] = []
    controls: string[] = []
    /** Set to hold frames unwritten, as a stalled connection does. */
    stalled = false
    private listeners = new Map<string, Listener[]>()
    constructor(
      public url: string,
      public options: { handshakeTimeout?: number; headers: Record<string, string> }
    ) {
      FakeWebSocket.instances.push(this)
    }
    on(ev: string, fn: Listener): void {
      this.listeners.set(ev, [...(this.listeners.get(ev) ?? []), fn])
    }
    private fire(ev: string, ...args: unknown[]): void {
      for (const fn of this.listeners.get(ev) ?? []) fn(...args)
    }
    send(data: Buffer | string, cb?: SendCb): void {
      if (this.stalled) return
      if (typeof data === 'string') this.controls.push(data)
      else this.sent.push(data)
      cb?.()
    }
    close(): void {
      this.readyState = FakeWebSocket.CLOSED
    }
    terminate(): void {
      this.drop()
    }
    open(): void {
      this.readyState = FakeWebSocket.OPEN
      this.fire('open')
    }
    ready(version?: string): void {
      const payload = { type: 'service_status', status: 'ready', idle_heartbeat: version }
      this.fire('message', JSON.stringify(payload), false)
    }
    ping(): void {
      if (this.readyState === FakeWebSocket.OPEN) this.fire('message', 'ping', false)
    }
    drop(code = 1006): void {
      this.readyState = FakeWebSocket.CLOSED
      this.fire('close', code, Buffer.from(''))
    }
  }
  return {
    FakeWebSocket,
    ipc: new Map<string, (...args: unknown[]) => unknown>(),
    messages: [] as { kind: string }[]
  }
})

vi.mock('ws', () => ({ default: h.FakeWebSocket }))
vi.mock('electron', () => ({
  app: { getPath: () => '/tmp' },
  ipcMain: {
    handle: (ch: string, fn: (...args: unknown[]) => void) => h.ipc.set(ch, fn),
    on: (ch: string, fn: (...args: unknown[]) => void) => h.ipc.set(ch, fn)
  },
  webContents: {
    fromId: () => ({
      isDestroyed: () => false,
      send: (_ch: string, msg: { kind: string }) => h.messages.push(msg)
    })
  }
}))
vi.mock('../observability/fallback', () => ({ recordFallback: vi.fn() }))

import { recordFallback } from '../observability/fallback'
import { LISTEN_HANDSHAKE_TIMEOUT_MS } from '../../shared/types'
import { registerOmiListenHandlers } from './omiListen'

type Ws = InstanceType<typeof h.FakeWebSocket>
const ID = 'conv'
const CHUNK_BYTES = 3200 // 100ms
const sender = { id: 1, once: vi.fn() }

function connect(extra = {}): Ws {
  h.ipc.get('omi-listen:start')!(
    { sender },
    { sessionId: ID, token: 't', language: 'en', source: 'mic', mode: 'conversation', ...extra }
  )
  return h.FakeWebSocket.instances.at(-1)!
}
const stop = (): unknown => h.ipc.get('omi-listen:stop')!({ sender }, ID)

let next = 0
/** Capture `seconds` of audio in real time: numbered 100ms chunks. The server pings. */
function capture(seconds: number, pings = true): void {
  for (let i = 0; i < seconds * 10; i++) {
    if (pings && i % 10 === 0) h.FakeWebSocket.instances.at(-1)!.ping()
    const pcm = new ArrayBuffer(CHUNK_BYTES)
    new DataView(pcm).setUint32(0, next++)
    h.ipc.get('omi-listen:feed')!({ sender }, ID, pcm)
    vi.advanceTimersByTime(100)
  }
}
const heard = (...sockets: Ws[]): number[] =>
  sockets
    .flatMap((ws) => ws.sent.filter((b) => b.byteLength === CHUNK_BYTES))
    .map((b) => b.readUInt32BE(0))
const range = (from: number, to: number): number[] =>
  Array.from({ length: to - from }, (_, i) => from + i)
const replayed = (): unknown[] => h.messages.filter((m) => m.kind === 'replayed')

beforeAll(() => registerOmiListenHandlers(() => true))
beforeEach(() => {
  vi.useFakeTimers()
  next = 0
  h.messages.length = 0
  vi.mocked(recordFallback).mockClear()
})
afterEach(() => {
  stop()
  vi.useRealTimers()
})

describe('conversation audio across an outage', () => {
  it('negotiates text only for this socket and keeps real digital silence binary', () => {
    const ws = connect()
    expect(ws.options.headers).toMatchObject({ Authorization: 'Bearer t', 'X-Listen-Idle': 'v1' })
    ws.open()
    ws.ready('v1')
    vi.advanceTimersByTime(29_999)
    expect(ws.controls).toEqual([])
    for (let tick = 1; tick <= 9; tick++) {
      ws.ping()
      vi.advanceTimersByTime(tick === 1 ? 1 : 15_000)
      expect(ws.controls).toHaveLength(tick)
    }
    expect(ws.controls).toEqual(Array(9).fill('{"type":"listen_idle_v1"}'))
    expect(ws.sent).toEqual([])
    h.ipc.get('omi-listen:feed')!({ sender }, ID, new ArrayBuffer(320))
    expect(ws.sent).toEqual([Buffer.alloc(320)])
    vi.advanceTimersByTime(15_000)
    expect(ws.controls).toHaveLength(9)
    ws.drop()
    const resumed = connect()
    resumed.open()
    resumed.ready()
    ws.ready('v1') // stale grant cannot affect the replacement socket
    vi.advanceTimersByTime(30_000)
    expect(resumed.controls).toEqual([])
    expect(resumed.sent).toEqual([Buffer.alloc(320)])
  })

  it('preserves the legacy heartbeat for an unknown version and still reaps a stale socket', () => {
    const ws = connect()
    ws.open()
    ws.ready('v2')
    vi.advanceTimersByTime(60_000)
    expect(ws.sent).toEqual([Buffer.alloc(320), Buffer.alloc(320)])
    expect(ws.controls).toEqual([])
    expect(ws.readyState).toBe(h.FakeWebSocket.CLOSED)
  })

  it('bounds each handshake', () => {
    expect(connect().options.handshakeTimeout).toBe(LISTEN_HANDSHAKE_TIMEOUT_MS)
  })

  it.each([30, 180])('replays a %ss outage once, in order, ahead of live audio', (outage) => {
    const first = connect()
    first.open()
    capture(2)
    first.drop()
    capture(outage)
    const second = connect()
    capture(1) // handshake
    second.open()
    capture(outage * 2.5) // live audio continues; the replay catches up at 1.43x
    expect(heard(first, second)).toEqual(range(0, next))
    expect(replayed()).toHaveLength(1)
    expect(replayed()[0]).toMatchObject({ droppedSeconds: 0 })
    expect(recordFallback).not.toHaveBeenCalled()

    // Caught up: live audio goes straight out again.
    const before = second.sent.length
    capture(0.1)
    expect(second.sent).toHaveLength(before + 1)
  })

  it('never sends faster than the server hands audio to live transcription', () => {
    connect().open()
    h.FakeWebSocket.instances.at(-1)!.drop()
    capture(180)
    const ws = connect()
    ws.open()
    expect(ws.sent).toHaveLength(50) // 5s
    for (let s = 1; s <= 60; s++) {
      capture(1)
      expect(ws.sent.length).toBeLessThanOrEqual(50 + s * 15) // 1.5x
    }
  })

  it('holds the replay back while the uplink is congested', () => {
    connect().open()
    h.FakeWebSocket.instances.at(-1)!.drop()
    capture(30)
    const ws = connect()
    ws.open()
    ws.bufferedAmount = 1_000_000
    capture(10)
    expect(ws.sent).toHaveLength(50)
    ws.bufferedAmount = 0
    capture(90)
    expect(heard(ws)).toEqual(range(0, next))
  })

  it('at the limit keeps the newest audio and counts the seconds dropped', () => {
    connect().open()
    h.FakeWebSocket.instances.at(-1)!.drop()
    capture(372)
    const ws = connect()
    ws.open()
    capture(900)
    expect(heard(ws)).toEqual(range(120, next)) // 12s dropped
    expect(replayed()).toEqual([expect.objectContaining({ droppedSeconds: 12 })])
    expect(recordFallback).toHaveBeenCalledWith(
      expect.objectContaining({ reason: 'buffer_full', outcome: 'degraded', droppedSeconds: 12 })
    )
  })

  it('repeated accept-then-close neither repeats, reorders nor skips audio', () => {
    const sockets = [connect()]
    sockets[0].open()
    sockets[0].drop()
    capture(60)
    for (let i = 0; i < 10; i++) {
      const ws = connect()
      sockets.push(ws)
      ws.open()
      capture(1)
      ws.drop()
      capture(2)
    }
    const last = connect()
    sockets.push(last)
    last.open()
    capture(150)
    expect(heard(...sockets)).toEqual(range(0, next))
  })

  it('sends frames the dead socket never wrote first on the next one', () => {
    const first = connect()
    first.open()
    capture(1)
    first.stalled = true
    capture(1)
    first.drop()
    capture(1)
    const second = connect()
    second.open()
    expect(heard(first, second)).toEqual(range(0, 30))
  })

  it('drops a silent socket at once instead of waiting out a close handshake', () => {
    const ws = connect()
    ws.open()
    capture(75, false)
    expect(h.messages.some((m) => m.kind === 'closed')).toBe(true)
    expect(ws.readyState).toBe(h.FakeWebSocket.CLOSED)
  })

  it('stopping during an outage frees the audio, reports it and leaves no timer', () => {
    connect().open()
    h.FakeWebSocket.instances.at(-1)!.drop()
    capture(20)
    expect(stop()).toBe(20)
    expect(recordFallback).toHaveBeenCalledWith(
      expect.objectContaining({ reason: 'session_stopped', droppedSeconds: 20 })
    )
    expect(vi.getTimerCount()).toBe(0)
    const ws = connect()
    ws.open()
    expect(ws.sent).toHaveLength(0)
  })

  it('stopping mid-replay sends the rest before closing', () => {
    connect().open()
    h.FakeWebSocket.instances.at(-1)!.drop()
    capture(60)
    const ws = connect()
    ws.open()
    expect(stop()).toBe(0)
    expect(heard(ws)).toEqual(range(0, 600))
    expect(vi.getTimerCount()).toBe(0)
  })

  it('kill switch: a long outage keeps 5s and flushes it at once, as before', () => {
    const off = { longReconnectBuffer: false }
    const first = connect(off)
    expect(first.options.handshakeTimeout).toBeUndefined()
    first.open()
    first.drop()
    capture(30)
    const ws = connect(off)
    ws.open()
    expect(heard(ws)).toEqual(range(250, 300))
    expect(replayed()).toEqual([])
  })
})
