import { describe, it, expect, vi, beforeAll } from 'vitest'

// Main-process PTT lane contract:
// - Audio fed while the socket is CONNECTING is buffered and flushed on 'open',
//   in order — speech during the handshake is never lost to the stream lane.
// - 'finalize' is only sent on an OPEN socket. The renderer only requests it
//   after observing 'connected'; a not-open call is a no-op (a hold released
//   mid-handshake batch-transcribes its locally-retained buffer instead).
// - A new PTT hold supersedes any prior PTT session for the same window, so
//   handshakes never pile up and contend (the old hold's stream death just means
//   it falls back to batch).

const h = vi.hoisted(() => {
  type Listener = (...args: unknown[]) => void
  class FakeWebSocket {
    static CONNECTING = 0
    static OPEN = 1
    static CLOSING = 2
    static CLOSED = 3
    static instances: FakeWebSocket[] = []
    readyState = FakeWebSocket.CONNECTING
    binaryType = ''
    sent: unknown[] = []
    private listeners = new Map<string, Listener[]>()
    constructor(public url: string) {
      FakeWebSocket.instances.push(this)
    }
    on(ev: string, fn: Listener): void {
      const arr = this.listeners.get(ev) ?? []
      arr.push(fn)
      this.listeners.set(ev, arr)
    }
    send(data: unknown, cb?: (err?: Error) => void): void {
      this.sent.push(data)
      cb?.()
    }
    close(): void {
      this.readyState = FakeWebSocket.CLOSED
    }
    simulateOpen(): void {
      this.readyState = FakeWebSocket.OPEN
      for (const fn of this.listeners.get('open') ?? []) fn()
    }
    simulateClose(code = 1006, reason = ''): void {
      this.readyState = FakeWebSocket.CLOSED
      for (const fn of this.listeners.get('close') ?? []) fn(code, Buffer.from(reason))
    }
  }
  const ipcHandlers = new Map<string, (...args: unknown[]) => void>()
  return { FakeWebSocket, ipcHandlers }
})

vi.mock('ws', () => ({ default: h.FakeWebSocket }))
vi.mock('electron', () => ({
  app: { getPath: () => '/tmp' },
  ipcMain: {
    handle: (ch: string, fn: (...args: unknown[]) => void) => h.ipcHandlers.set(ch, fn),
    on: (ch: string, fn: (...args: unknown[]) => void) => h.ipcHandlers.set(ch, fn)
  },
  webContents: {
    fromId: () => ({ isDestroyed: () => false, send: () => {} })
  }
}))

import { isListenSessionOwnedBy, registerOmiListenHandlers } from './omiListen'

const ipc = {
  start: (sessionId: string, ownerId = 1, mode = 'ptt', extra = {}) =>
    h.ipcHandlers.get('omi-listen:start')!(
      { sender: { id: ownerId, once: vi.fn() } },
      { sessionId, token: 'tok', language: 'en', source: 'mic', mode, ...extra }
    ),
  feed: (sessionId: string, bytes: number, ownerId = 1) =>
    h.ipcHandlers.get('omi-listen:feed')!(
      { sender: { id: ownerId } },
      sessionId,
      new ArrayBuffer(bytes)
    ),
  finalize: (sessionId: string, ownerId = 1) =>
    h.ipcHandlers.get('omi-listen:finalize')!({ sender: { id: ownerId } }, sessionId),
  stop: (sessionId: string, ownerId = 1) =>
    h.ipcHandlers.get('omi-listen:stop')!({ sender: { id: ownerId } }, sessionId)
}

function lastWs(): InstanceType<typeof h.FakeWebSocket> {
  return h.FakeWebSocket.instances[h.FakeWebSocket.instances.length - 1]
}

beforeAll(() => {
  registerOmiListenHandlers((ownerId) => ownerId !== 99)
})

describe('PTT stream lane', () => {
  it('rejects session creation from an untrusted window', () => {
    expect(() => ipc.start('denied-lane', 99)).toThrow(
      'listen session is not allowed from this window'
    )
  })

  it('buffers pre-OPEN audio and flushes it in order on open', () => {
    ipc.start('flush-1')
    const ws = lastWs()
    ipc.feed('flush-1', 8192)
    ipc.feed('flush-1', 4096)
    expect(ws.sent).toHaveLength(0)
    ws.simulateOpen()
    expect(ws.sent).toHaveLength(2)
    expect((ws.sent[0] as Buffer).byteLength).toBe(8192)
    expect((ws.sent[1] as Buffer).byteLength).toBe(4096)
  })

  it('sends finalize on an OPEN socket', () => {
    ipc.start('open-1')
    const ws = lastWs()
    ws.simulateOpen()
    ipc.finalize('open-1')
    expect(ws.sent).toContain('finalize')
  })

  it('finalize while still CONNECTING is a no-op (renderer contract: batch instead)', () => {
    ipc.start('early-1')
    const ws = lastWs()
    ipc.feed('early-1', 8192)
    ipc.finalize('early-1')
    ws.simulateOpen()
    // The buffered audio flushes, but no finalize was queued or sent.
    expect(ws.sent.filter((m) => m === 'finalize')).toHaveLength(0)
    expect(ws.sent).toHaveLength(1)
  })

  it('a new PTT hold supersedes the prior PTT session for the same window', () => {
    ipc.start('hold-a', 7)
    const first = lastWs()
    ipc.start('hold-b', 7)
    const second = lastWs()
    expect(first.readyState).toBe(h.FakeWebSocket.CLOSED)
    expect(second.readyState).toBe(h.FakeWebSocket.CONNECTING)
    // The superseded session is gone — feeding it is a no-op.
    ipc.feed('hold-a', 8192)
    second.simulateOpen()
    expect(first.sent).toHaveLength(0)
  })

  it("does not supersede a different window's PTT session", () => {
    ipc.start('win1-hold', 11)
    const first = lastWs()
    ipc.start('win2-hold', 12)
    expect(first.readyState).toBe(h.FakeWebSocket.CONNECTING)
  })

  it('a new PTT hold never kills a same-window screen-session lane (mode transcribe)', () => {
    // Screen lanes ride the same transcribe-stream endpoint but must survive PTT
    // holds — the supersede sweep matches mode === 'ptt' only.
    ipc.start('screen-mic', 21, 'transcribe')
    const screenLane = lastWs()
    ipc.start('hold-x', 21, 'ptt')
    expect(screenLane.readyState).toBe(h.FakeWebSocket.CONNECTING)
  })

  it('finalize works for transcribe (screen-lane) sessions on an OPEN socket', () => {
    ipc.start('screen-sys', 22, 'transcribe')
    const ws = lastWs()
    ws.simulateOpen()
    ipc.finalize('screen-sys', 22)
    expect(ws.sent).toContain('finalize')
  })

  it('rejects cross-window feed, finalize, and stop operations', () => {
    ipc.start('owned-lane', 31, 'transcribe')
    const ws = lastWs()
    ws.simulateOpen()

    ipc.feed('owned-lane', 64, 32)
    ipc.finalize('owned-lane', 32)
    ipc.stop('owned-lane', 32)

    expect(ws.sent).toHaveLength(0)
    expect(ws.readyState).toBe(h.FakeWebSocket.OPEN)
    ipc.stop('owned-lane', 31)
    expect(ws.readyState).toBe(h.FakeWebSocket.CLOSED)
  })

  it('retains ownership after a socket drop so the owner can stop local audio', () => {
    ipc.start('dropped-lane', 41, 'transcribe')
    const ws = lastWs()
    ws.simulateClose()

    expect(isListenSessionOwnedBy('dropped-lane', 41)).toBe(true)
    expect(isListenSessionOwnedBy('dropped-lane', 42)).toBe(false)

    ipc.stop('dropped-lane', 41)
    expect(isListenSessionOwnedBy('dropped-lane', 41)).toBe(false)
  })
})

// WIN-AUDIO-002: a conversation socket that drops keeps its session and buffers PCM
// until the renderer reopens the same id; PTT and transcribe still end on close.
describe('conversation reconnect keeps PCM', () => {
  const feedMarked = (sessionId: string, marker: number, bytes: number, ownerId = 1): void => {
    const buf = new ArrayBuffer(bytes)
    new Uint8Array(buf)[0] = marker
    h.ipcHandlers.get('omi-listen:feed')!({ sender: { id: ownerId } }, sessionId, buf)
  }
  const markers = (ws: InstanceType<typeof h.FakeWebSocket>): number[] =>
    // OPEN sends the ArrayBuffer as fed; a flushed chunk is a Buffer.
    ws.sent.map((m) => new Uint8Array(m instanceof ArrayBuffer ? m : (m as Buffer))[0])

  it('flushes audio fed after a drop, in order, on the reopened socket', () => {
    ipc.start('conv-1', 1, 'conversation')
    const first = lastWs()
    first.simulateOpen()
    feedMarked('conv-1', 1, 100)
    feedMarked('conv-1', 2, 200)
    expect(first.sent.map((m) => (m as ArrayBuffer).byteLength)).toEqual([100, 200])

    first.simulateClose(1006)
    feedMarked('conv-1', 3, 300)
    feedMarked('conv-1', 4, 400)

    ipc.start('conv-1', 1, 'conversation')
    const second = lastWs()
    expect(second).not.toBe(first)
    second.simulateOpen()
    expect(markers(second)).toEqual([3, 4])

    // The old socket closing again must not touch the replacement.
    first.simulateClose(1006)
    expect(second.readyState).toBe(h.FakeWebSocket.OPEN)
    feedMarked('conv-1', 5, 10)
    expect(markers(second)).toEqual([3, 4, 5])
    ipc.stop('conv-1')
  })

  it('kill switch: caps the buffered PCM at 5s by dropping the oldest chunk', () => {
    ipc.start('conv-cap', 1, 'conversation', { longReconnectBuffer: false })
    const first = lastWs()
    first.simulateOpen()
    first.simulateClose(1006)
    feedMarked('conv-cap', 1, 80000)
    feedMarked('conv-cap', 2, 80000)
    feedMarked('conv-cap', 3, 80000)
    ipc.start('conv-cap', 1, 'conversation', { longReconnectBuffer: false })
    lastWs().simulateOpen()
    expect(markers(lastWs())).toEqual([2, 3]) // all at once, no pacing
    ipc.stop('conv-cap')
  })

  it('a transcribe lane still drops its session on close', () => {
    ipc.start('tr-1', 1, 'transcribe')
    lastWs().simulateOpen()
    lastWs().simulateClose(1006)
    feedMarked('tr-1', 1, 100)
    ipc.start('tr-1', 1, 'transcribe')
    lastWs().simulateOpen()
    expect(lastWs().sent).toHaveLength(0)
    ipc.stop('tr-1')
  })

  it('stop after a drop discards the buffer and the ownership', () => {
    ipc.start('conv-stop', 1, 'conversation')
    lastWs().simulateOpen()
    lastWs().simulateClose(1006)
    ipc.stop('conv-stop')
    feedMarked('conv-stop', 1, 100)
    expect(isListenSessionOwnedBy('conv-stop', 1)).toBe(false)
    ipc.start('conv-stop', 1, 'conversation')
    lastWs().simulateOpen()
    expect(lastWs().sent).toHaveLength(0)
    ipc.stop('conv-stop')
  })
})
