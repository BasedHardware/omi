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

/** An account change starts now. What was recorded before it can no longer be saved. */
export function startNewLocalData(): void {
  localData += 1
  localDataOwner = null
}

export function handLocalDataTo(uid: string): void {
  localDataOwner = uid
}

export function getLocalDataId(): number {
  return localData
}

/** Whether a recording that started in this local data can still be saved. `owner` is given when
 *  nobody is signed in any more: throws unless the local data is known to be that account's. */
export function takesRecording(startedIn?: number, owner?: string): boolean {
  if (startedIn !== undefined && startedIn !== localData) return false
  if (owner !== undefined && owner !== localDataOwner) {
    throw new Error('the local data of this account was not ready')
  }
  return true
}
