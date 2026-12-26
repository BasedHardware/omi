import { app } from 'electron'
import { createHash } from 'crypto'
import { join, relative, sep } from 'path'
import { mkdirSync } from 'fs'
import { readdir } from 'fs/promises'

/** Root dir for rewind JPEGs: <userData>/rewind. Day dirs directly under it were
 *  written before each account had its own dir; their rows still point there. */
export function rewindRoot(): string {
  return join(app.getPath('userData'), 'rewind')
}

/** Matches the per-account dirs under the root. */
export const ACCOUNT_DIR_RE = /^account-[0-9a-f]{32}$/
export const DAY_DIR_RE = /^\d{4}-\d{2}-\d{2}$/

/** What every per-account dir path starts with. */
export function rewindAccountsPrefix(): string {
  return join(rewindRoot(), 'account-')
}

/** The name is a hash, so the uid is not written to disk. */
export function accountDirName(uid: string): string {
  return `account-${createHash('sha256').update(uid).digest('hex').slice(0, 32)}`
}

/** One account's dir. */
export function rewindAccountDir(uid: string): string {
  return join(rewindRoot(), accountDirName(uid))
}

/** True for a file in one of the older day dirs that every account shared. */
export function isSharedFrame(root: string, path: string): boolean {
  const parts = relative(root, path).split(sep)
  return parts.length === 2 && DAY_DIR_RE.test(parts[0])
}

/** True for a file `uid` may see: in its own dir, or in an older shared day dir. */
export function isAccountFrame(root: string, path: string, uid: string): boolean {
  const parts = relative(root, path).toLowerCase().split(sep)
  return (parts.length > 1 && parts[0] === accountDirName(uid)) || isSharedFrame(root, path)
}

/** The names of the real dirs in `dir`. A link could lead out of the folder. */
export async function realSubdirs(dir: string): Promise<string[]> {
  const entries = await readdir(dir, { withFileTypes: true }).catch(() => [])
  return entries.filter((e) => e.isDirectory()).map((e) => e.name)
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
