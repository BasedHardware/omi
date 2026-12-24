import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { ListenRecovery, sweepRecovery } from './listenRecovery'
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
    /** Set to hold frames unwritten, as a stalled connection does. */
    stalled = false
    private listeners = new Map<string, Listener[]>()
    constructor(
      public url: string,
      public options: { handshakeTimeout?: number }
    ) {
      FakeWebSocket.instances.push(this)
    }
    on(ev: string, fn: Listener): void {
      this.listeners.set(ev, [...(this.listeners.get(ev) ?? []), fn])
    }
    private fire(ev: string, ...args: unknown[]): void {
      for (const fn of this.listeners.get(ev) ?? []) fn(...args)
    }
    send(data: Buffer, cb?: SendCb): void {
      if (this.stalled) return
      this.sent.push(data)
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
    ping(): void {
      if (this.readyState === FakeWebSocket.OPEN) this.fire('message', 'ping', false)
    }
    refuse(): void {
      this.fire('message', JSON.stringify({ type: 'listen_storage_full', version: 1 }), false)
    }
    drop(code = 1006, reason = ''): void {
      this.readyState = FakeWebSocket.CLOSED
      this.fire('close', code, Buffer.from(reason))
    }
  }
  return {
    FakeWebSocket,
    ipc: new Map<string, (...args: unknown[]) => unknown>(),
    messages: [] as { kind: string }[]
  }
})

vi.mock('ws', () => ({ default: h.FakeWebSocket }))
vi.mock('../auth/firebaseIdToken', () => ({
  verifyFirebaseIdToken: vi.fn(async (token: string) =>
    token === 'first' ? 'synthetic' : token === 'second' ? 'other' : null
  )
}))
import { setBackendSession } from '../assistants/core/session'
vi.mock('electron', () => ({
  safeStorage: {
    isEncryptionAvailable: () => true,
    getSelectedStorageBackend: () => 'test',
    encryptString: (s: string) => Buffer.from(s),
    decryptString: (b: Buffer) => b.toString()
  },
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
    capture(outage + 5) // live audio continues; the replay catches up at 2x
    expect(heard(first, second)).toEqual(range(0, next))
    expect(replayed()).toHaveLength(1)
    expect(replayed()[0]).toMatchObject({ droppedSeconds: 0 })
    expect(recordFallback).not.toHaveBeenCalled()

    // Caught up: live audio goes straight out again.
    const before = second.sent.length
    capture(0.1)
    expect(second.sent).toHaveLength(before + 1)
  })

  it('never sends faster than the opening burst plus twice real time', () => {
    connect().open()
    h.FakeWebSocket.instances.at(-1)!.drop()
    capture(180)
    const ws = connect()
    ws.open()
    expect(ws.sent).toHaveLength(50) // 5s
    for (let s = 1; s <= 60; s++) {
      capture(1)
      expect(ws.sent.length).toBeLessThanOrEqual(50 + s * 20)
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
    capture(40)
    expect(heard(ws)).toEqual(range(0, next))
  })

  it('at the limit keeps the newest audio and counts the seconds dropped', () => {
    connect().open()
    h.FakeWebSocket.instances.at(-1)!.drop()
    capture(372)
    const ws = connect()
    ws.open()
    capture(400)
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

describe('opt-in desktop held storage', () => {
  const token = 'x.' + Buffer.from('{"sub":"synthetic"}').toString('base64url') + '.x'
  const open = async (): Promise<Ws> => {
    await h.ipc.get('omi-listen:start')!(
      { sender },
      { sessionId: ID, token, language: 'en', source: 'mic', mode: 'conversation' }
    )
    return h.FakeWebSocket.instances.at(-1)!
  }
  let root: string
  beforeEach(() => {
    root = mkdtempSync(join(tmpdir(), 'listen-test-'))
    vi.stubEnv('OMI_LISTEN_RECOVERY_DIR', root)
    setBackendSession({ apiBase: '', desktopApiBase: '', token: 'first' })
    new ListenRecovery(root, 'synthetic').setEnabled(true)
  })
  afterEach(() => {
    stop()
    setBackendSession(null)
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
    rmSync(root, { force: true, recursive: true })
  })

  it.each(['event', 'reason'])(
    'fences watchdog on %s, retains sent audio, resumes in order',
    async (signal) => {
      const first = await open()
      first.open()
      capture(1)
      if (signal === 'event') first.refuse()
      else first.drop(1011, 'listen_storage_full_v1')
      const n = h.FakeWebSocket.instances.length
      capture(2, false)
      vi.advanceTimersByTime(180000)
      const probe = vi.fn(async () => Response.json({ available: false }))
      vi.stubGlobal('fetch', probe)
      await open()
      await vi.advanceTimersByTimeAsync(1)
      expect(h.FakeWebSocket.instances.length).toBe(n)
      expect(heard(first)).toEqual(range(0, 10))
      probe.mockResolvedValueOnce(Response.json({ available: true }))
      await open()
      await vi.advanceTimersByTimeAsync(1)
      expect(h.FakeWebSocket.instances.length).toBe(n + 1)
      const second = h.FakeWebSocket.instances.at(-1)!
      second.open()
      capture(1)
      expect(heard(first, second)).toEqual(range(0, 40))
      stop()
      const store = new ListenRecovery(root, 'synthetic')
      const local = store.recover(store.clips()[0])
      expect(local.subarray(44)).toEqual(Buffer.concat([...first.sent, ...second.sent]))
    }
  )

  it('keeps a playable copy across stop and restart, never uploads it into a different recording', async () => {
    const ws = await open()
    ws.open()
    capture(1)
    ws.refuse()
    capture(1)
    stop()
    const before = h.FakeWebSocket.instances.length
    await open()
    capture(1)
    expect(h.FakeWebSocket.instances.length).toBe(before)
    const store = new ListenRecovery(root, 'synthetic')
    expect(store.clips()).toHaveLength(1)
    expect(store.recover(store.clips()[0]).length).toBe(44 + 20 * CHUNK_BYTES)
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json({ available: true }))
    )
    await open()
    await vi.advanceTimersByTimeAsync(1)
    const resumed = h.FakeWebSocket.instances.at(-1)!
    resumed.open()
    expect(heard(resumed)).toEqual(range(20, 30))
    stop()
    const pcm = Buffer.concat(store.clips().map((id) => store.recover(id).subarray(44)))
    expect(range(0, 30).map((i) => pcm.readUInt32BE(i * CHUNK_BYTES))).toEqual(range(0, 30))
  })

  it('preserves the prefix at the bound and isolates accounts', () => {
    const copy = new ListenRecovery(root, 'one', 36)
    expect(() => copy.append(Buffer.alloc(2))).toThrow()
    copy.setEnabled(true)
    copy.prepare()
    copy.append(Buffer.from([1, 2, 3, 4]))
    copy.pause()
    expect(() => copy.append(Buffer.alloc(2))).toThrow()
    copy.close()
    expect(copy.recover(copy.clips()[0]).subarray(44)).toEqual(Buffer.from([1, 2, 3, 4]))
    expect(new ListenRecovery(root, 'one').paused).toBe(true)
    expect(new ListenRecovery(root, 'two').paused).toBe(false)
  })

  it('revokes the old writer, fences stale requests and never reads another account', async () => {
    const manage = (uid: string, action: object): unknown =>
      h.ipc.get('omi-listen:recovery')!({ sender }, uid, action)
    const ws = await open()
    ws.open()
    capture(1)
    ws.refuse()
    const stale = manage('synthetic', { type: 'list' })
    setBackendSession({ apiBase: '', desktopApiBase: '', token: 'second' })
    await expect(stale).rejects.toThrow()
    capture(1, false)
    const store = new ListenRecovery(root, 'synthetic')
    const id = store.clips()[0]
    const dir = join(root, store.owner)
    expect(readFileSync(join(dir, id)).includes(ws.sent[0])).toBe(false)
    await expect(manage('synthetic', { type: 'play', id })).rejects.toThrow()
    await expect(manage('other', { type: 'list' })).resolves.toMatchObject({
      clips: [],
      paused: false,
      enabled: false
    })
    await expect(manage('other', { type: 'play', id })).rejects.toThrow()
    await expect(
      manage('other', { type: 'delete', id: '../' + store.owner + '/' + id })
    ).rejects.toThrow()
    await expect(open()).rejects.toThrow('ListenRecoveryError')
    setBackendSession({ apiBase: '', desktopApiBase: '', token: 'first' })
    await expect(manage('synthetic', { type: 'play', id })).resolves.toMatchObject({
      audio: store.recover(id)
    })
    expect(store.recover(id).length).toBe(44 + 10 * CHUNK_BYTES)
    await expect(manage('synthetic', { type: 'delete', id })).resolves.toMatchObject({
      clips: [],
      paused: true
    })
    expect(readdirSync(dir)).not.toContain(id)
  })

  it('keeps an uncertain send only in local playback when both refusal signals vanish', async () => {
    const ws = await open()
    ws.open()
    ws.stalled = true
    capture(1)
    ws.drop(1006)
    capture(1, false)
    const nextSocket = await open()
    nextSocket.open()
    expect(heard(nextSocket)).toEqual(range(10, 20))
    stop()
    const store = new ListenRecovery(root, 'synthetic')
    const local = store.recover(store.clips()[0]).subarray(44)
    expect(range(0, 20).map((i) => local.readUInt32BE(i * CHUNK_BYTES))).toEqual(range(0, 20))
    vi.advanceTimersByTime(86400001)
    expect(store.clips()).toEqual([])
  })

  it('migrates a draft WAV while signed out and rejects modified ciphertext', () => {
    const store = new ListenRecovery(root, 'synthetic')
    store.prepare()
    store.append(Buffer.alloc(CHUNK_BYTES, 17))
    store.close()
    store.setEnabled(false)
    const original = store.clips()[0]
    const wav = store.recover(original)
    store.delete(original)
    const dir = join(root, store.owner)
    const legacy =
      new Date().toISOString().replace(/:/g, '-') + '-00000000-0000-4000-8000-000000000001.wav'
    writeFileSync(join(dir, legacy), wav)
    setBackendSession(null)
    sweepRecovery(root)
    expect(readdirSync(dir)).not.toContain(legacy)
    expect(store.enabled).toBe(false)
    const id = store.clips()[0]
    expect(store.recover(id)).toEqual(wav)
    const file = join(dir, id)
    const encrypted = readFileSync(file)
    encrypted[17] ^= 1
    writeFileSync(file, encrypted)
    expect(() => store.recover(id)).toThrow()
  })

  it('requires a positive capacity read after consent is withdrawn', async () => {
    const store = new ListenRecovery(root, 'synthetic')
    store.prepare()
    store.pause()
    store.setEnabled(false)
    const probe = vi.fn(async () => Response.json({ available: false }))
    vi.stubGlobal('fetch', probe)
    const count = h.FakeWebSocket.instances.length
    await expect(open()).rejects.toThrow()
    expect(h.FakeWebSocket.instances.length).toBe(count)
    probe.mockResolvedValueOnce(Response.json({ available: true }))
    const socket = await open()
    socket.open()
    capture(1)
    stop()
    expect(store.clips()).toEqual([])
  })

  it('does not record before consent', async () => {
    const store = new ListenRecovery(root, 'synthetic')
    store.setEnabled(false)
    const ws = await open()
    ws.open()
    capture(1)
    stop()
    expect(store.clips()).toEqual([])
  })

  it('preserves generic 1011 reconnect recovery', async () => {
    const ws = await open()
    ws.open()
    ws.drop(1011)
    capture(1)
    const nextSocket = await open()
    nextSocket.open()
    expect(heard(nextSocket)).toEqual(range(0, 10))
  })
})
