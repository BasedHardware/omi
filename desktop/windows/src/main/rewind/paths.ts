import { app } from 'electron'
import { createHash } from 'crypto'
import { join } from 'path'
import { mkdirSync } from 'fs'

/** Root dir for rewind JPEGs: <userData>/rewind. Day dirs directly under it were
 *  written before each account had its own dir; their rows still point there. */
export function rewindRoot(): string {
  return join(app.getPath('userData'), 'rewind')
}

/** Matches the per-account dirs under the root. */
export const ACCOUNT_DIR_RE = /^account-[0-9a-f]{32}$/

/** One account's dir. The name is a hash, so the uid is not written to disk. */
export function rewindAccountDir(uid: string): string {
  const name = createHash('sha256').update(uid).digest('hex').slice(0, 32)
  return join(rewindRoot(), `account-${name}`)
}

/** An account's per-day subdir (YYYY-MM-DD), created if missing. */
export function rewindDayDir(uid: string, tsMs: number): string {
  const d = new Date(tsMs)
  const day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(
    d.getDate()
  ).padStart(2, '0')}`
  const dir = join(rewindAccountDir(uid), day)
  mkdirSync(dir, { recursive: true })
  return dir
}

/** Absolute path for a frame's JPEG: <root>/<account>/<day>/<ts>.jpg */
export function rewindFramePath(uid: string, tsMs: number): string {
  return join(rewindDayDir(uid, tsMs), `${tsMs}.jpg`)
}
