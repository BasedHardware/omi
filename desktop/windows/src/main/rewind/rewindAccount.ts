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
