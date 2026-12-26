// Work that outlives one request (timers, paced loops, multi-step jobs) belongs to the
// account that started it. It captures the owner first and asks again after every wait.
import { auth, onAuthStateChanged } from './firebase'
import { accountReady, LAST_UID_KEY } from './authTeardown'

/**
 * A check that stays true while the account signed in now is still signed in. It is
 * false from the start when nobody is signed in, or while this device is still being
 * switched to the account: local data can belong to the previous one until then.
 */
export function captureOwner(): () => boolean {
  const uid = auth.currentUser?.uid
  if (!uid || localStorage.getItem(LAST_UID_KEY) !== uid) return () => false
  return () => auth.currentUser?.uid === uid
}

/**
 * The same check for a mounted part of the signed-in app. When it mounts before the
 * saved session is restored, the first account it sees is its owner.
 */
export function mountedOwner(): () => boolean {
  let uid = auth.currentUser?.uid
  return () => {
    uid ??= auth.currentUser?.uid
    return auth.currentUser?.uid === uid
  }
}

// Every sign-out and sign-in of another account, counted from the first use on.
let accountChanges = 0
let watching = false
const changeListeners = new Set<() => void>()
function watchAccount(): void {
  if (watching) return
  watching = true
  let last = auth.currentUser?.uid ?? null
  onAuthStateChanged(auth, (user) => {
    const uid = user?.uid ?? null
    if (uid === last) return
    last = uid
    accountChanged()
  })
}
function accountChanged(): void {
  accountChanges++
  for (const fn of changeListeners) {
    try {
      fn()
    } catch (e) {
      console.warn('[owner-guard] an account listener failed:', (e as Error).message)
    }
  }
}

// Above zero from the moment the person signs out until that is over. Firebase still reports
// the account during most of it.
let signingOut = 0

/** Ends every session now, before the local wipe. Returns what to call when it is over. */
export function endSessions(): () => void {
  signingOut++
  accountChanged()
  let over = false
  return () => {
    if (over) return
    over = true
    signingOut--
    accountChanged() // if the sign-out failed, what was cleared for it loads again
  }
}

/**
 * For something a person chose on screen, such as a selection to delete, and for lists that
 * are stored under their account. True only while Firebase, the stored uid and the prepared
 * local data all name the account it started with. A sign-out or another account ends it for
 * good, also when the same person signs in again.
 */
export function captureSession(): () => boolean {
  watchAccount()
  const uid = auth.currentUser?.uid
  const start = accountChanges
  const holds = (): boolean =>
    !!uid &&
    !signingOut &&
    accountChanges === start &&
    auth.currentUser?.uid === uid &&
    localStorage.getItem(LAST_UID_KEY) === uid &&
    accountReady(uid)
  return holds() ? holds : () => false
}

/**
 * The same for a part of the app that can open before the saved sign-in is restored. Until
 * then it waits for the account this device is set up for, and for no other: anybody else, a
 * sign-out, or a device without an account ends it for good.
 */
export function captureFirstSession(): () => boolean {
  if (auth.currentUser) return captureSession()
  watchAccount()
  const saved = localStorage.getItem(LAST_UID_KEY)
  const start = accountChanges
  const restoring = (): boolean => {
    if (!saved || signingOut || localStorage.getItem(LAST_UID_KEY) !== saved) return false
    const uid = auth.currentUser?.uid
    return uid ? uid === saved && accountChanges <= start + 1 : accountChanges === start
  }
  let session: (() => boolean) | null = null
  return () => {
    if (!session) {
      if (!restoring()) session = () => false
      else if (accountChanges === start || !accountReady(saved!)) return true
      else session = captureSession()
    }
    return session()
  }
}

/** Calls `fn` when a sign-out starts, and after each sign-out or sign-in of another account. */
export function onAccountChange(fn: () => void): () => void {
  watchAccount()
  changeListeners.add(fn)
  return () => {
    changeListeners.delete(fn)
  }
}
