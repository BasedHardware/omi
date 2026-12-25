// @vitest-environment jsdom
// Screen capture starts only after an account switch has finished clearing local data.
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  emit: (() => {}) as (u: { uid: string } | null) => void,
  reconcile: vi.fn<(uid: string | null) => Promise<void>>(),
  secondary: false
}))
vi.mock('../lib/firebase', () => ({
  auth: h.auth,
  onAuthStateChanged: (_auth: unknown, cb: typeof h.emit) => {
    h.emit = cb
    return () => {}
  }
}))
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
    renderHook(() => useAuth())
    await signIn('b')
    await signIn(null)
    await act(async () => ready())
    expect(rewindSetAccount).not.toHaveBeenCalledWith('b')
  })

  it('leaves the account to the main window', async () => {
    h.secondary = true
    renderHook(() => useAuth())
    await signIn('a')
    expect(rewindSetAccount).not.toHaveBeenCalled()
  })
})
