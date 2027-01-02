// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  get: vi.fn(),
  show: vi.fn()
}))
vi.mock('./firebase', () => ({ auth: h.auth }))
vi.mock('./analytics', () => ({ trackEvent: vi.fn() }))
vi.mock('./apiClient', () => ({ omiApi: { get: h.get } }))

const answer = (enabled: boolean): unknown => ({
  data: { flags: [{ key: 'windows_recording_recovery_kill', enabled }] }
})

beforeEach(() => {
  vi.resetModules()
  vi.clearAllMocks()
  h.auth.currentUser = { uid: 'a' }
  ;(window as unknown as { omi: unknown }).omi = { whatsNewShow: h.show }
})

describe('requestWhatsNew', () => {
  it('asks for the pop-up in normal use, offline and signed out', async () => {
    const { requestWhatsNew } = await import('./whatsNew')
    h.get.mockRejectedValueOnce(new Error('offline'))
    await requestWhatsNew()
    h.get.mockResolvedValueOnce(answer(false))
    await requestWhatsNew()
    h.auth.currentUser = null
    await requestWhatsNew()
    expect(h.show).toHaveBeenCalledTimes(3)
  })

  it('waits while the kill switch is on, also when another caller started the fetch', async () => {
    const { requestWhatsNew } = await import('./whatsNew')
    const { refreshRecordingRecovery } = await import('./recordingRecovery')
    let reply = (_: unknown): void => {}
    h.get.mockReturnValueOnce(new Promise((resolve) => (reply = resolve)))
    void refreshRecordingRecovery()
    const asked = requestWhatsNew()
    reply(answer(true))
    await asked
    expect(h.get).toHaveBeenCalledOnce()
    expect(h.show).not.toHaveBeenCalled()
  })
})
