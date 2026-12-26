// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  listener: (_user: { uid: string } | null): void => {}
}))
vi.mock('./firebase', () => ({
  auth: h.auth,
  onAuthStateChanged: (_auth: unknown, fn: typeof h.listener) => {
    h.listener = fn
    return () => {}
  }
}))

import { LAST_UID_KEY } from './authTeardown'
import { captureOwner, captureSession, mountedOwner, onAccountChange } from './ownerGuard'

beforeEach(() => {
  localStorage.clear()
  h.auth.currentUser = null
})

describe('captureOwner', () => {
  it('holds while the same account is signed in, across a re-login', () => {
    h.auth.currentUser = { uid: 'a' }
    localStorage.setItem(LAST_UID_KEY, 'a')
    const sameOwner = captureOwner()
    expect(sameOwner()).toBe(true)
    h.auth.currentUser = null
    expect(sameOwner()).toBe(false)
    h.auth.currentUser = { uid: 'b' }
    expect(sameOwner()).toBe(false)
    h.auth.currentUser = { uid: 'a' }
    expect(sameOwner()).toBe(true)
  })

  it('never holds for work started while signed out', () => {
    const sameOwner = captureOwner()
    h.auth.currentUser = { uid: 'a' }
    localStorage.setItem(LAST_UID_KEY, 'a')
    expect(sameOwner()).toBe(false)
  })

  it('does not start work until local data was switched to the account', () => {
    localStorage.setItem(LAST_UID_KEY, 'a')
    h.auth.currentUser = { uid: 'b' }
    expect(captureOwner()()).toBe(false)
    localStorage.setItem(LAST_UID_KEY, 'b')
    expect(captureOwner()()).toBe(true)
  })
})

it('mountedOwner belongs to the first account it sees', () => {
  const sameOwner = mountedOwner()
  expect(sameOwner()).toBe(true)
  h.auth.currentUser = { uid: 'a' }
  expect(sameOwner()).toBe(true)
  h.auth.currentUser = { uid: 'b' }
  expect(sameOwner()).toBe(false)
})

describe('captureSession', () => {
  const signIn = (uid: string | null): void => {
    h.auth.currentUser = uid ? { uid } : null
    h.listener(h.auth.currentUser)
  }

  it.each([null, 'b'])('ends for good when %s comes in between', (between) => {
    localStorage.setItem(LAST_UID_KEY, 'a')
    h.auth.currentUser = { uid: 'a' }
    const changed = vi.fn()
    const off = onAccountChange(changed)
    signIn('a')
    const session = captureSession()
    changed.mockClear()
    expect(session()).toBe(true)
    h.listener(h.auth.currentUser) // the same account again is no change
    expect(session()).toBe(true)
    expect(changed).not.toHaveBeenCalled()

    signIn(between)
    expect(session()).toBe(false)
    signIn('a')
    expect(session()).toBe(false)
    expect(changed).toHaveBeenCalledTimes(2)
    expect(captureSession()()).toBe(true)

    off()
    signIn(null)
    expect(changed).toHaveBeenCalledTimes(2)
  })

  it('sees the other account before its sign-in is announced', () => {
    localStorage.setItem(LAST_UID_KEY, 'a')
    signIn('a')
    const session = captureSession()
    h.auth.currentUser = { uid: 'b' }
    expect(session()).toBe(false)
  })
})
