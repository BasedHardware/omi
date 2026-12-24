// The one gate every recording upload passes, whichever window sends it. The main
// window and the hidden capture window each run their own copy of the sync client, so
// only the main process can stop both while sign-out decides what to delete.

/** Longer than the 12s request timeout in apiClient.ts, so a sent request has ended. */
export const SETTLE_LIMIT_MS = 15_000
/** A pause nobody ends (the window reloaded, or its dialog was closed by navigation)
 * lifts by itself, so uploads cannot stay off. */
export const PAUSE_LIMIT_MS = 10 * 60_000

let paused = false
let period = 0
let running = 0
let idle: (() => void)[] = []
let lift: ReturnType<typeof setTimeout> | undefined

/** A ticket for one upload, or null while paused. Every ticket needs one endUpload. */
export function beginUpload(): number | null {
  if (paused) return null
  running++
  return period
}

/** Asked before each send, retries included. A ticket from before a pause never sends
 * again, even after uploads resume. */
export function mayUpload(ticket: number | null): boolean {
  return !paused && ticket === period
}

export function endUpload(): void {
  running--
  if (running > 0) return
  idle.forEach((resolve) => resolve())
  idle = []
}

/** Stop new uploads, then wait for the ones already sent to finish. */
export async function pauseUploads(): Promise<void> {
  if (!paused) period++
  paused = true
  clearTimeout(lift)
  lift = setTimeout(resumeUploads, PAUSE_LIMIT_MS)
  if (running === 0) return
  let limit: ReturnType<typeof setTimeout> | undefined
  await new Promise<void>((resolve) => {
    idle.push(resolve)
    limit = setTimeout(resolve, SETTLE_LIMIT_MS)
  })
  clearTimeout(limit)
}

export function resumeUploads(): void {
  paused = false
  clearTimeout(lift)
}
