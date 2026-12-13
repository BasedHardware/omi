// Verifies the real apiClient + authSession + authSessionScope wiring across
// Firebase's initial onAuthStateChanged hydration event on app launch: startup
// requests started before that first emission must succeed, while requests
// crossing a subsequent sign-out/account change must still reject.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AxiosAdapter } from 'axios'

const h = vi.hoisted(() => ({
  authObj: { currentUser: null as { getIdToken: (force?: boolean) => Promise<string> } | null },
  authCb: undefined as ((u: unknown) => void) | undefined,
  signOut: vi.fn(async () => {}),
  toast: vi.fn()
}))

vi.mock('firebase/auth', () => ({ signOut: h.signOut }))
vi.mock('./firebase', () => ({
  auth: h.authObj,
  onAuthStateChanged: (_a: unknown, cb: (u: unknown) => void) => {
    h.authCb = cb
    return () => {}
  }
}))
vi.mock('./toast', () => ({ toast: h.toast }))
vi.mock('./clientDevice', () => ({ getWindowsDeviceIdHash: async () => 'synthetic-device' }))

import { __resetReauthGuardForTest } from './authSession'
import { omiApi } from './apiClient'

beforeEach(() => {
  h.authObj.currentUser = null
  __resetReauthGuardForTest()
})

afterEach(() => vi.restoreAllMocks())

describe('apiClient startup across initial Firebase auth emission', () => {
  it('does not reject an in-flight startup request when Firebase emits initial auth state', async () => {
    let started = (): void => {}
    let finish = (): void => {
      throw new Error('adapter not started')
    }
    const start = new Promise<void>((resolve) => {
      started = resolve
    })
    const adapter: AxiosAdapter = (config) =>
      new Promise((resolve) => {
        finish = () =>
          resolve({ data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config })
        started()
      })
    const previous = omiApi.defaults.adapter
    omiApi.defaults.adapter = adapter
    try {
      const pending = omiApi.get('/v1/startup-check')
      await start
      // Initial auth hydration fires while the startup request is in flight.
      h.authCb?.({ uid: 'startup-user' })
      finish()
      const res = await pending
      expect(res.data).toEqual({ ok: true })
    } finally {
      omiApi.defaults.adapter = previous
    }
  })

  it('still rejects an in-flight request when a subsequent sign-out fires after initial hydration', async () => {
    // Hydrate initial auth state first.
    h.authCb?.({ uid: 'user-a' })
    let started = (): void => {}
    let finish = (): void => {
      throw new Error('adapter not started')
    }
    const start = new Promise<void>((resolve) => {
      started = resolve
    })
    const adapter: AxiosAdapter = (config) =>
      new Promise((resolve) => {
        finish = () =>
          resolve({ data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config })
        started()
      })
    const previous = omiApi.defaults.adapter
    omiApi.defaults.adapter = adapter
    try {
      const pending = expect(omiApi.get('/v3/memories')).rejects.toThrow('sign-in changed')
      await start
      h.authCb?.(null)
      finish()
      await pending
    } finally {
      omiApi.defaults.adapter = previous
    }
  })
})
