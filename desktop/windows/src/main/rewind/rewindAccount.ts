// Which signed-in account Rewind is working for right now. null while nobody is
// signed in, while sign-out clears local data, and at launch until the main window
// has resolved auth. Capture and OCR stop while it is null.
//
// The epoch moves on every change. Work that awaits something pins it first and drops
// its result if it moved: row ids are reused after a wipe, so a late write could
// otherwise attach to the wrong frame.

let account: string | null = null
let epoch = 0

const listeners = new Set<(account: string | null) => void>()

export function onRewindAccountChange(fn: (account: string | null) => void): void {
  listeners.add(fn)
}

export function setRewindAccount(uid: string | null): void {
  const next = uid || null
  if (next === account) return
  account = next
  epoch += 1
  for (const fn of listeners) fn(next)
}

export function getRewindAccount(): string | null {
  return account
}

export function getRewindAccountEpoch(): number {
  return epoch
}
