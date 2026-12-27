// Work that outlives one request (timers, paced loops, multi-step jobs) belongs to the
// account that started it. It captures the owner first and asks again after every wait.
import { auth } from './firebase'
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
