// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ auth: { currentUser: null as { uid: string } | null } }))
vi.mock('./firebase', () => ({ auth: h.auth }))

import { LAST_UID_KEY } from './authTeardown'
import { captureOwner, mountedOwner } from './ownerGuard'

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
