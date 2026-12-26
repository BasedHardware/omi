// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'

// The local wipe takes seconds, and Firebase names the account until it is over.
const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string; getIdToken: () => Promise<string> } | null },
  signOut: vi.fn(),
  wiped: (): void => {}
}))
vi.mock('firebase/app', () => ({ initializeApp: () => ({}) }))
vi.mock('firebase/auth', () => ({
  initializeAuth: () => h.auth,
  getAuth: () => h.auth,
  onAuthStateChanged: () => () => {},
  signInWithCustomToken: vi.fn(),
  updateProfile: vi.fn(),
  signOut: h.signOut,
  browserLocalPersistence: {}
}))
vi.mock('./encryptedAuthPersistence', () => ({
  encryptedAuthPersistence: {},
  scrubLegacyPlaintextAuth: vi.fn()
}))

import { reconcileAccountForSignIn } from './authTeardown'
import { signOutUser } from './firebase'
import { captureSession } from './ownerGuard'

describe('signOutUser', () => {
  beforeEach(async () => {
    localStorage.clear()
    h.auth.currentUser = { uid: 'a', getIdToken: async () => 'token' }
    h.signOut.mockReset().mockImplementation(async () => {
      h.auth.currentUser = null
    })
    window.omi = {
      wipeUserData: () => new Promise<void>((resolve) => (h.wiped = resolve)),
      byokDeactivate: async () => {},
      rewindSetAccount: async () => {}
    } as unknown as typeof window.omi
    await reconcileAccountForSignIn('a')
  })

  it('ends what was chosen before the wipe starts, not after it', async () => {
    const session = captureSession()
    expect(session()).toBe(true)
    const done = signOutUser()
    expect(session()).toBe(false)
    expect(captureSession()()).toBe(false)
    await vi.waitFor(() => {
      h.wiped()
      expect(h.signOut).toHaveBeenCalled()
    })
    await done
  })

  it('lets the person go on when the sign-out itself fails', async () => {
    h.signOut.mockRejectedValue(new Error('offline'))
    const done = signOutUser().catch((e: Error) => e.message)
    await vi.waitFor(() => {
      h.wiped()
      expect(h.signOut).toHaveBeenCalled()
    })
    expect(await done).toBe('offline')
    expect(captureSession()()).toBe(true)
  })
})
