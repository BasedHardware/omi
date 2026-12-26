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

import { LAST_UID_KEY, reconcileAccountForSignIn } from './authTeardown'
import {
  captureFirstSession,
  captureOwner,
  captureSession,
  endSessions,
  mountedOwner,
  onAccountChange
} from './ownerGuard'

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
  /** What useAuth does on a sign-in: wipe if needed, then name the account on this device. */
  const prepare = (uid: string): Promise<void> => reconcileAccountForSignIn(uid)

  it.each([null, 'b'])('ends for good when %s comes in between', async (between) => {
    signIn('a')
    await prepare('a')
    const changed = vi.fn()
    const off = onAccountChange(changed)
    const session = captureSession()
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

  it('sees the other account before its sign-in is announced', async () => {
    signIn('a')
    await prepare('a')
    const session = captureSession()
    h.auth.currentUser = { uid: 'b' }
    expect(session()).toBe(false)
  })

  it('ends when another window names another account on this device', async () => {
    signIn('a')
    await prepare('a')
    const session = captureSession()
    localStorage.setItem(LAST_UID_KEY, 'b')
    expect(session()).toBe(false)
  })

  it('does not start while a switch to B and back to A is still being worked off', async () => {
    signIn('a')
    await prepare('a')
    let wiped = (): void => {}
    vi.stubGlobal('window', {
      omi: { wipeUserData: () => new Promise<void>((resolve) => (wiped = resolve)) }
    })
    signIn('b')
    const toB = prepare('b')
    await Promise.resolve()
    signIn('a')
    const backToA = prepare('a')
    // Firebase and the stored uid both say A again, but B's turn comes first.
    expect(localStorage.getItem(LAST_UID_KEY)).toBe('a')
    const session = captureSession()
    expect(session()).toBe(false)
    wiped()
    await toB
    await vi.waitFor(() => expect(localStorage.getItem(LAST_UID_KEY)).toBe('b'))
    expect(captureSession()()).toBe(false)
    await vi.waitFor(() => {
      wiped()
      expect(localStorage.getItem(LAST_UID_KEY)).toBe('a')
    })
    await backToA
    expect(session()).toBe(false) // what was asked too early stays refused
    expect(captureSession()()).toBe(true)
    vi.unstubAllGlobals()
  })

  it('ends when the person starts to sign out, and none begins until that is over', async () => {
    signIn('a')
    await prepare('a')
    const changed = vi.fn()
    const off = onAccountChange(changed)
    const session = captureSession()
    const over = endSessions()
    expect(session()).toBe(false)
    expect(changed).toHaveBeenCalledTimes(1)
    expect(captureSession()()).toBe(false)
    over()
    expect(session()).toBe(false)
    expect(captureSession()()).toBe(true)
    off()
  })
})

describe('captureFirstSession', () => {
  const signIn = async (uid: string): Promise<void> => {
    h.auth.currentUser = { uid }
    await reconcileAccountForSignIn(uid)
    h.listener(h.auth.currentUser)
  }

  it('takes the session of the account of this device, and only that one', async () => {
    localStorage.setItem(LAST_UID_KEY, 'a')
    h.listener(null)
    const first = captureFirstSession()
    expect(first()).toBe(true)
    await signIn('a')
    expect(first()).toBe(true)
    h.auth.currentUser = null
    h.listener(null)
    expect(first()).toBe(false)
    await signIn('a')
    expect(first()).toBe(false)
  })

  it('stays open while that sign-in is announced and set up', async () => {
    await signIn('other')
    localStorage.setItem(LAST_UID_KEY, 'a')
    h.auth.currentUser = null
    h.listener(null)
    const first = captureFirstSession()
    h.auth.currentUser = { uid: 'a' }
    expect(first()).toBe(true)
    h.listener(h.auth.currentUser)
    expect(first()).toBe(true)
    await reconcileAccountForSignIn('a')
    expect(first()).toBe(true)
  })

  it('waits for no other sign-in', async () => {
    localStorage.setItem(LAST_UID_KEY, 'a')
    h.listener(null)
    const asked = captureFirstSession()
    const notAsked = captureFirstSession()
    expect(asked()).toBe(true)
    h.auth.currentUser = { uid: 'b' } // not announced yet
    expect(asked()).toBe(false)
    await signIn('b')
    expect(asked()).toBe(false)
    h.auth.currentUser = null
    h.listener(null)
    localStorage.setItem(LAST_UID_KEY, 'a')
    await signIn('a')
    expect(asked()).toBe(false)
    expect(notAsked()).toBe(false) // asked for the first time only now
  })

  it('is closed on a device without an account', async () => {
    h.listener(null)
    const first = captureFirstSession()
    expect(first()).toBe(false)
    await signIn('a')
    expect(first()).toBe(false)
  })

  it.each(['it signed in and out again', 'another window names another one'])(
    'waits no longer for its account when %s',
    async (how) => {
      localStorage.setItem(LAST_UID_KEY, 'a')
      h.listener(null)
      const first = captureFirstSession()
      if (how.startsWith('it')) {
        await signIn('a')
        h.auth.currentUser = null
        h.listener(null)
      } else localStorage.setItem(LAST_UID_KEY, 'b')
      expect(first()).toBe(false)
    }
  )

  it('is closed while a sign-out runs with nobody signed in', () => {
    localStorage.setItem(LAST_UID_KEY, 'a')
    h.listener(null)
    const first = captureFirstSession()
    const over = endSessions()
    expect(first()).toBe(false)
    expect(captureFirstSession()()).toBe(false)
    over()
  })
})

describe('endSessions', () => {
  it('stays closed until every sign-out is over, and counts each once', async () => {
    h.auth.currentUser = { uid: 'a' }
    await reconcileAccountForSignIn('a')
    const first = endSessions()
    const second = endSessions()
    first()
    first()
    expect(captureSession()()).toBe(false)
    second()
    expect(captureSession()()).toBe(true)
  })

  it('tells the other listeners when one fails, also once a failed sign-out is over', () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const offBad = onAccountChange(() => {
      throw new Error('broken')
    })
    const told = vi.fn()
    const off = onAccountChange(told)
    endSessions()()
    expect(told).toHaveBeenCalledTimes(2)
    offBad()
    off()
  })
})
