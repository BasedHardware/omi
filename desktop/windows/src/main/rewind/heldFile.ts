// held.db: the Rewind rows of an account that is away, inside that account's dir.
import { existsSync, lstatSync, readdirSync, renameSync } from 'fs'
import { join } from 'path'
import { heldRewindImagePaths, isHeldFileDamaged } from '../ipc/db'
import { rewindAccountDir } from './paths'

export const HELD_DB = 'held.db'
/** A held.db that SQLite can no longer read, set aside so it blocks nobody. */
const UNREADABLE_RE = /^held-unreadable-\d+\.db$/

/** Paths and file names stay out of the log. */
export function reason(e: unknown): string {
  const { code, name } = e as NodeJS.ErrnoException
  return code ?? name ?? 'Error'
}

export function isRealDir(path: string): boolean {
  return lstatSync(path, { throwIfNoEntry: false })?.isDirectory() ?? false
}

export function unreadableFiles(dir: string): string[] {
  return isRealDir(dir) ? readdirSync(dir).filter((n) => UNREADABLE_RE.test(n)) : []
}

/** True while rows of this account wait to be restored. */
export function isRewindWaiting(uid: string): boolean {
  return existsSync(join(rewindAccountDir(uid), HELD_DB))
}

/** True while an account has files whose rows are not back in the main database. */
export function hasHeldRewind(uid: string): boolean {
  return hasHeld(rewindAccountDir(uid))
}

export function hasHeld(dir: string): boolean {
  return existsSync(join(dir, HELD_DB)) || unreadableFiles(dir).length > 0
}

/** The held file, unless it is damaged: then it is set aside and does not count. */
export function usableHeldFile(dir: string): string | null {
  const file = join(dir, HELD_DB)
  if (!isRealDir(dir) || !existsSync(file)) return null
  if (!isHeldFileDamaged(file)) return file
  renameSync(file, join(dir, `held-unreadable-${Date.now()}.db`))
  return null
}

/** The files that rows in held.db name. Throws while it is in use. */
export function heldImagePaths(dir: string): string[] {
  const file = usableHeldFile(dir)
  return file ? heldRewindImagePaths(file) : []
}
