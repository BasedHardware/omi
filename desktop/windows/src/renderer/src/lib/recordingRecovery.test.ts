import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  auth: { currentUser: { uid: 'a' } as { uid: string } | null },
  get: vi.fn()
}))
vi.mock('./firebase', () => ({ auth: h.auth }))
vi.mock('./analytics', () => ({ trackEvent: vi.fn() }))
vi.mock('./apiClient', () => ({ omiApi: { get: h.get } }))

const answer = (enabled: boolean): unknown => ({
  data: { flags: [{ key: 'windows_recording_recovery_kill', enabled }] }
})

async function load(): Promise<typeof import('./recordingRecovery')> {
  vi.resetModules()
  return import('./recordingRecovery')
}

beforeEach(() => {
  h.auth.currentUser = { uid: 'a' }
  h.get.mockReset()
})

describe('recording recovery kill switch', () => {
  it('is on when the flag is unset, inactive, or cannot be read', async () => {
    const m = await load()
    expect(m.recordingRecoveryEnabled()).toBe(true)
    h.get.mockRejectedValueOnce(new Error('offline'))
    await m.refreshRecordingRecovery()
    expect(m.recordingRecoveryEnabled()).toBe(true)
    h.get.mockResolvedValueOnce(answer(false))
    await m.refreshRecordingRecovery() // a failure does not start the 30-minute wait
    expect(h.get).toHaveBeenCalledTimes(2)
    expect(m.recordingRecoveryEnabled()).toBe(true)
  })

  it('turns off for the account it is served to, and only that one', async () => {
    const m = await load()
    h.get.mockResolvedValueOnce(answer(true))
    await m.refreshRecordingRecovery()
    expect(m.recordingRecoveryEnabled()).toBe(false)
    await m.refreshRecordingRecovery()
    expect(h.get).toHaveBeenCalledOnce()
    h.auth.currentUser = { uid: 'b' }
    expect(m.recordingRecoveryEnabled()).toBe(true)
  })
})
