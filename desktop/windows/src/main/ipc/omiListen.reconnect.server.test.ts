import { afterAll, beforeAll, expect, it, vi } from 'vitest'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { AddressInfo } from 'net'
import type { WebSocket as ServerSocket } from 'ws'

// The same replay against a real WebSocket server: what the server receives, and in
// what order, when a connection dies and when the session stops mid-replay.

const h = vi.hoisted(() => ({
  port: 0,
  ipc: new Map<string, (...args: unknown[]) => unknown>(),
  kinds: [] as string[]
}))

vi.mock('ws', async (importOriginal) => {
  const { default: Real } = await importOriginal<typeof import('ws')>()
  class LocalWebSocket extends Real {
    constructor(_url: string, options: object) {
      super(`ws://127.0.0.1:${h.port}`, options)
    }
  }
  return { default: LocalWebSocket }
})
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
      send: (_ch: string, msg: { kind: string }) => h.kinds.push(msg.kind)
    })
  }
}))

import { ListenRecovery } from './listenRecovery'
import { registerOmiListenHandlers } from './omiListen'

const { WebSocketServer } = await vi.importActual<typeof import('ws')>('ws')
const server = new WebSocketServer({ port: 0, host: '127.0.0.1' })
const received: number[] = []
const accepted: ServerSocket[] = []

beforeAll(async () => {
  if (!server.address()) await new Promise((resolve) => server.once('listening', resolve))
  h.port = (server.address() as AddressInfo).port
  server.on('connection', (ws) => {
    accepted.push(ws)
    ws.on('message', (data) => received.push((data as Buffer).readUInt32BE(0)))
  })
  registerOmiListenHandlers(() => true)
})
afterAll(() => {
  for (const ws of server.clients) ws.terminate()
  server.close()
})

it('the server hears one ordered copy across a drop and a stop mid-replay', async () => {
  const sender = { id: 1, once: vi.fn() }
  const call = (channel: string, ...args: unknown[]): unknown =>
    h.ipc.get(`omi-listen:${channel}`)!({ sender }, ...args)
  const start = (): unknown =>
    call('start', {
      sessionId: 'c',
      token: 't',
      deviceIdHash: 'd',
      language: 'en',
      source: 'mic',
      mode: 'conversation'
    })
  let next = 0
  const feed = (chunks: number): void => {
    for (let i = 0; i < chunks; i++) {
      const pcm = new ArrayBuffer(3200)
      new DataView(pcm).setUint32(0, next++)
      call('feed', 'c', pcm)
    }
  }

  start()
  await vi.waitFor(() => expect(h.kinds).toContain('connected'))
  feed(20)
  await vi.waitFor(() => expect(received).toHaveLength(20))

  accepted[0].terminate()
  await vi.waitFor(() => expect(h.kinds).toContain('closed'))
  feed(1800) // 180s
  start()
  await vi.waitFor(() => expect(received.length).toBeGreaterThan(75)) // paced ticks running
  expect(received.length).toBeLessThan(200)
  feed(5)
  expect(call('stop', 'c')).toBe(0)

  await vi.waitFor(() => expect(received).toHaveLength(next), { timeout: 5000 })
  expect(received).toEqual(Array.from({ length: next }, (_, i) => i))
})

it('retains a successful write when storage refuses and sends only the unsent suffix after confirmation', async () => {
  const root = mkdtempSync(join(tmpdir(), 'listen-loopback-'))
  vi.stubEnv('OMI_LISTEN_RECOVERY_DIR', root)
  const sender = { id: 2, once: vi.fn() }
  const call = (channel: string, ...args: unknown[]): unknown =>
    h.ipc.get('omi-listen:' + channel)!({ sender }, ...args)
  const start = (): unknown =>
    call('start', {
      sessionId: 'recovery',
      token: 'x.' + Buffer.from('{"sub":"synthetic"}').toString('base64url') + '.x',
      deviceIdHash: '12345678',
      language: 'en',
      source: 'mic',
      mode: 'conversation'
    })
  setBackendSession({ apiBase: '', desktopApiBase: '', token: 'first' })
  const store = new ListenRecovery(root, 'synthetic')
  store.setEnabled(true)
  const first = accepted.length
  const baseline = received.length
  const pcm = Array.from({ length: 30 }, (_, i) => {
    const bytes = new ArrayBuffer(3200)
    new DataView(bytes).setUint32(0, i)
    return bytes
  })
  try {
    await start()
    await vi.waitFor(() => expect(accepted.length).toBe(first + 1))
    for (const bytes of pcm.slice(0, 10)) call('feed', 'recovery', bytes)
    await vi.waitFor(() => expect(received.length).toBe(baseline + 10))
    accepted[first].send(JSON.stringify({ type: 'listen_storage_full', version: 1 }))
    await vi.waitFor(() => expect(h.kinds).toContain('storage-paused'))
    for (const bytes of pcm.slice(10)) call('feed', 'recovery', bytes)
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json({ available: false }))
    )
    await start()
    await vi.waitFor(() => expect(h.kinds.filter((k) => k === 'storage-paused')).toHaveLength(2))
    expect(accepted.length).toBe(first + 1)
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json({ available: true }))
    )
    await start()
    await vi.waitFor(() => expect(received.length).toBe(baseline + pcm.length))
    expect(received.slice(baseline)).toEqual(pcm.map((_, i) => i))
    call('stop', 'recovery')
    const wav = store.recover(store.clips()[0])
    expect(wav.subarray(44).equals(Buffer.concat(pcm.map((bytes) => Buffer.from(bytes))))).toBe(
      true
    )
  } finally {
    call('stop', 'recovery')
    setBackendSession(null)
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
    rmSync(root, { recursive: true, force: true })
  }
})
