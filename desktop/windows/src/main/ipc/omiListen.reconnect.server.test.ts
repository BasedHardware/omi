import { afterAll, beforeAll, expect, it, vi } from 'vitest'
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
vi.mock('electron', () => ({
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
