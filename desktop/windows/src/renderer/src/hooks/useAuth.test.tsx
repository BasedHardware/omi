// @vitest-environment jsdom
// Screen capture starts only after an account switch has finished clearing local data.
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  emit: (() => {}) as (u: { uid: string } | null) => void,
  reconcile: vi.fn<(uid: string | null) => Promise<void>>(),
  secondary: false,
  signOut: vi.fn(async () => {}),
  toast: vi.fn()
}))
vi.mock('../lib/firebase', () => ({
  auth: h.auth,
  onAuthStateChanged: (_auth: unknown, cb: typeof h.emit) => {
    h.emit = cb
    return () => {}
  }
}))
vi.mock('firebase/auth', () => ({ signOut: h.signOut }))
vi.mock('../lib/toast', () => ({ toast: h.toast }))
vi.mock('../lib/authTeardown', () => ({ reconcileAccountForSignIn: h.reconcile }))
vi.mock('../lib/windowRole', () => ({ isSecondaryWindow: () => h.secondary }))
vi.mock('../lib/dev/benchAuth', () => ({ getBenchUser: () => null }))
vi.mock('../lib/dev/e2eAuth', () => ({ getE2EUser: () => null }))

import { useAuth } from './useAuth'

const rewindSetAccount = vi.fn(async () => {})

async function signIn(uid: string | null): Promise<void> {
  h.auth.currentUser = uid ? { uid } : null
  await act(async () => h.emit(h.auth.currentUser))
}

beforeEach(() => {
  rewindSetAccount.mockClear()
  h.signOut.mockClear()
  h.toast.mockClear()
  h.reconcile.mockReset().mockResolvedValue(undefined)
  h.secondary = false
  ;(window as unknown as { omi: unknown }).omi = { rewindSetAccount }
})

describe('useAuth and the Rewind account', () => {
  it('sets the account only after local data is ready', async () => {
    let ready!: () => void
    h.reconcile.mockReturnValueOnce(new Promise((r) => (ready = r)))
    const { result } = renderHook(() => useAuth())
    await signIn('b')
    expect(rewindSetAccount).not.toHaveBeenCalled()
    await act(async () => ready())
    expect(rewindSetAccount).toHaveBeenCalledWith('b')
    expect(result.current.user).toEqual({ uid: 'b' })
  })

  it('clears the account on sign-out', async () => {
    renderHook(() => useAuth())
    await signIn('a')
    await signIn(null)
    expect(rewindSetAccount).toHaveBeenLastCalledWith(null)
  })

  it('does not set an account that signed out while its data was being prepared', async () => {
    let ready!: () => void
    h.reconcile.mockReturnValueOnce(new Promise((r) => (ready = r)))
    const { result } = renderHook(() => useAuth())
    await signIn('b')
    await signIn(null)
    await act(async () => ready())
    expect(rewindSetAccount).not.toHaveBeenCalledWith('b')
    expect(result.current).toEqual({ user: null, loading: false })
  })

  it('opens only the newest account when two sign in quickly', async () => {
    let readyB!: () => void
    let readyC!: () => void
    h.reconcile.mockReturnValueOnce(new Promise((r) => (readyB = r)))
    h.reconcile.mockReturnValueOnce(new Promise((r) => (readyC = r)))
    const { result } = renderHook(() => useAuth())
    await signIn('b')
    await signIn('c')
    await act(async () => readyB())
    expect(rewindSetAccount).not.toHaveBeenCalled()
    expect(result.current.user).toBeNull()
    await act(async () => readyC())
    expect(rewindSetAccount).toHaveBeenCalledExactlyOnceWith('c')
    expect(result.current.user).toEqual({ uid: 'c' })
  })

  it('signs out again when local data could not be prepared', async () => {
    h.reconcile.mockRejectedValueOnce(new Error('locked'))
    h.signOut.mockRejectedValueOnce(new Error('storage'))
    const { result } = renderHook(() => useAuth())
    await signIn('b')
    expect(rewindSetAccount).not.toHaveBeenCalled()
    expect(h.signOut).toHaveBeenCalledTimes(1)
    expect(h.toast).toHaveBeenCalledTimes(1)
    expect(result.current).toEqual({ user: null, loading: false })
  })

  it('leaves the account to the main window', async () => {
    h.secondary = true
    renderHook(() => useAuth())
    await signIn('a')
    expect(rewindSetAccount).not.toHaveBeenCalled()
  })
})
