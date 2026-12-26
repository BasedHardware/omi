// Work that outlives one request (timers, paced loops, multi-step jobs) belongs to the
// account that started it. It captures the owner first and asks again after every wait.
import { auth, onAuthStateChanged } from './firebase'
import { LAST_UID_KEY } from './authTeardown'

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
    accountChanges++
    changeListeners.forEach((fn) => fn())
  })
}

/**
 * captureOwner for something a person chose on screen, such as a selection to delete. A
 * sign-out or another account ends it for good, also when the same person signs in again.
 */
export function captureSession(): () => boolean {
  watchAccount()
  const sameOwner = captureOwner()
  const start = accountChanges
  return () => accountChanges === start && sameOwner()
}

/** Calls `fn` after each sign-out and each sign-in of another account. */
export function onAccountChange(fn: () => void): () => void {
  watchAccount()
  changeListeners.add(fn)
  return () => {
    changeListeners.delete(fn)
  }
}
