// Which signed-in account Rewind is working for right now. null while nobody is
// signed in, while sign-out clears local data, and at launch until the main window
// has resolved auth. Capture and OCR stop while it is null.
//
// The epoch moves on every request to change it. Work that awaits something pins it first and drops
// its result if it moved.

let account: string | null = null
let epoch = 0

const listeners = new Set<(account: string | null) => void>()

export function onRewindAccountChange(fn: (account: string | null) => void): void {
  listeners.add(fn)
}

export function setRewindAccount(uid: string | null): void {
  const next = uid || null
  epoch += 1
  if (next === account) return
  account = next
  for (const fn of listeners) {
    try {
      fn(next)
    } catch (e) {
      console.warn('[rewind] account listener failed:', (e as Error).message)
    }
  }
}

export function getRewindAccount(): string | null {
  return account
}

export function getRewindAccountEpoch(): number {
  return epoch
}

// Counts the account changes that clear local data, and names the account it was handed to since
// the last one. That account keeps it while its session is expired.
let localData = 0
let localDataOwner: string | null = null

const localDataListeners = new Set<() => void>()

/** Told when local data starts anew and when it is handed over. Not when a session expires. */
export function onLocalDataChange(fn: () => void): () => void {
  localDataListeners.add(fn)
  return () => void localDataListeners.delete(fn)
}

function localDataChanged(): void {
  for (const fn of localDataListeners) {
    try {
      fn()
    } catch (e) {
      console.warn('[rewind] local data listener failed:', (e as Error).message)
    }
  }
}

/** An account change starts now. What was recorded before it can no longer be saved. */
export function startNewLocalData(): void {
  localData += 1
  localDataOwner = null
  localDataChanged()
}

/** Throws when it still is another account's: that needs a clearing first. */
export function handLocalDataTo(uid: string): void {
  if (uid === localDataOwner) return
  if (localDataOwner !== null) throw new Error('the local data was not cleared')
  localDataOwner = uid
  localDataChanged()
}

export function getLocalDataId(): number {
  return localData
}

export function getLocalDataOwner(): string | null {
  return localDataOwner
}

/** Whether a recording that started in this local data can still be saved. One that names its
 *  local data or its account has to name both: throws unless the data is known to be that
 *  account's. */
export function takesRecording(startedIn?: number, owner?: string): boolean {
  if (startedIn === undefined && owner === undefined) return true
  if (typeof startedIn === 'number' && startedIn !== localData) return false
  if (typeof startedIn !== 'number' || !owner || owner !== localDataOwner) {
    throw new Error('the local data of this account was not ready')
  }
  return true
}
