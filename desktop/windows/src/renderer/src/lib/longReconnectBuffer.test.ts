import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  auth: { currentUser: { uid: 'a' } as { uid: string } | null },
  get: vi.fn()
}))
vi.mock('./firebase', () => ({ auth: h.auth }))
vi.mock('./apiClient', () => ({ omiApi: { get: h.get } }))

const KEY = 'desktop_long_reconnect_buffer_kill'
const answer = (enabled: boolean): unknown => ({ data: { flags: [{ key: KEY, enabled }] } })

async function load(): Promise<typeof import('./longReconnectBuffer')> {
  vi.resetModules()
  return import('./longReconnectBuffer')
}

beforeEach(() => {
  h.auth.currentUser = { uid: 'a' }
  h.get.mockReset()
})

describe('long reconnect buffer kill switch', () => {
  it('is on when the flag is unset, inactive, or cannot be read', async () => {
    const m = await load()
    expect(m.longReconnectBufferEnabled()).toBe(true)
    h.get.mockRejectedValueOnce(new Error('offline'))
    await m.refreshLongReconnectBuffer()
    expect(m.longReconnectBufferEnabled()).toBe(true)
    h.get.mockResolvedValueOnce(answer(false))
    await m.refreshLongReconnectBuffer() // a failure does not start the 30-minute wait
    expect(h.get).toHaveBeenCalledTimes(2)
    expect(m.longReconnectBufferEnabled()).toBe(true)
  })

  it('turns off for the account it is served to, and only that one', async () => {
    const m = await load()
    h.get.mockResolvedValueOnce(answer(true))
    await m.refreshLongReconnectBuffer()
    expect(m.longReconnectBufferEnabled()).toBe(false)
    await m.refreshLongReconnectBuffer()
    expect(h.get).toHaveBeenCalledOnce()
    h.auth.currentUser = { uid: 'b' }
    expect(m.longReconnectBufferEnabled()).toBe(true)
  })
})
