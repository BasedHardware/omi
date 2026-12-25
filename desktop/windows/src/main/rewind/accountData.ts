// What happens to Rewind history when the account changes.
//
//   - Sign-out by the person: history is erased, rows and files.
//   - Anything else (an expired session, then another account): history is kept for its
//     owner. The rows wait in held.db inside the owner's dir, and the files stay there.
//
// Nothing here deletes outside <userData>/rewind.
import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'fs'
import { mkdir, readdir, readFile, rename, rm, rmdir, stat, unlink, writeFile } from 'fs/promises'
import { join, sep } from 'path'
import {
  allRewindImagePaths,
  holdRewindRows,
  pruneHeldRewindRows,
  restoreRewindRows,
  wipeUserData
} from '../ipc/db'
import { removeRewindFrame } from './frameFile'
import { parseFrameTs } from './orphanSelection'
import { ACCOUNT_DIR_RE, rewindAccountDir, rewindRoot } from './paths'
import { getRewindAccount } from './rewindAccount'
import { getPersistedRewindSettings } from './rewindSettings'
import { retentionCutoff } from './retentionSelection'

export type AccountChange = 'sign-out' | 'switch'

const HELD_DB = 'held.db'
/** A held.db that can no longer be read, set aside so it does not block other accounts. */
const UNREADABLE_DB = 'held-unreadable.db'
/** The owner's "Keep history for" setting: the next account may change its own. */
const HELD_RETENTION = 'held-retention.json'
const TRASH_RE = /^\.trash-/
const TRASH_LIST = 'files.json'
const DAY_DIR_RE = /^\d{4}-\d{2}-\d{2}$/
/** Windows refuses to move or delete a file another process still has open. */
const RETRY = { maxRetries: 5, retryDelay: 100 }

/** True while an account has files whose rows are not back in the main database. */
export function hasHeldRewind(uid: string): boolean {
  const dir = rewindAccountDir(uid)
  return existsSync(join(dir, HELD_DB)) || existsSync(join(dir, UNREADABLE_DB))
}

/** Clear the local store for an account change. `uid` is the account that is leaving.
 *  Throws, with everything still in place, when its history cannot be kept. */
export async function clearAccountData(uid: string | null, change: AccountChange): Promise<void> {
  if (change === 'switch' && uid) hold(uid)
  const imagePaths = change === 'sign-out' ? allRewindImagePaths() : []
  await wipeUserData()
  if (change === 'sign-out') await eraseFiles(uid, imagePaths)
}

function hold(uid: string): void {
  if (allRewindImagePaths().length === 0) return
  const dir = rewindAccountDir(uid)
  mkdirSync(dir, { recursive: true })
  const file = join(dir, HELD_DB)
  const existed = existsSync(file)
  try {
    holdRewindRows(file)
  } catch (e) {
    if (!existed) throw e
    renameSync(file, join(dir, UNREADABLE_DB))
    holdRewindRows(file)
  }
  const { retentionDays } = getPersistedRewindSettings()
  writeFileSync(join(dir, HELD_RETENTION), JSON.stringify({ retentionDays }), 'utf-8')
}

/** Bring back the history that was kept for `uid`, if any. Synchronous, so no account
 *  change can come in between. */
export function restoreAccountData(uid: string): void {
  const dir = rewindAccountDir(uid)
  if (!existsSync(join(dir, HELD_DB))) return
  restoreRewindRows(join(dir, HELD_DB))
  rmSync(join(dir, HELD_DB), { force: true, ...RETRY })
  rmSync(join(dir, HELD_RETENTION), { force: true, ...RETRY })
}

// The files are moved out of reach first and deleted in the background: a long history
// is tens of thousands of files. A quit in between is finished at the next launch.
async function eraseFiles(uid: string | null, imagePaths: string[]): Promise<void> {
  const root = rewindRoot()
  const dir = uid ? rewindAccountDir(uid) : null
  const elsewhere = imagePaths.filter((p) => !dir || !p.startsWith(dir + sep))
  if (elsewhere.length === 0 && !(dir && existsSync(dir))) return
  const trash = join(root, `.trash-${Date.now()}`)
  await mkdir(trash, { recursive: true })
  await writeFile(join(trash, TRASH_LIST), JSON.stringify(elsewhere), 'utf-8')
  if (dir && existsSync(dir)) {
    try {
      await rename(dir, join(trash, 'account'))
    } catch {
      await rm(dir, { recursive: true, force: true, ...RETRY })
    }
  }
  void emptyRewindTrash()
}

/** Finish deleting history that was erased at sign-out. */
export async function emptyRewindTrash(): Promise<void> {
  const root = rewindRoot()
  const names = await readdir(root).catch(() => [] as string[])
  for (const name of names.filter((n) => TRASH_RE.test(n))) {
    const trash = join(root, name)
    try {
      const list = await readFile(join(trash, TRASH_LIST), 'utf-8').catch(() => '[]')
      const files = JSON.parse(list) as string[]
      for (let i = 0; i < files.length; i += 50) {
        await Promise.all(
          files.slice(i, i + 50).map((f) => removeRewindFrame(root, f).catch(() => undefined))
        )
      }
      await rm(trash, { recursive: true, force: true, ...RETRY })
    } catch (e) {
      console.warn('[rewind] could not finish erasing history:', (e as Error).message)
    }
  }
}

function heldRetentionDays(dir: string): number | null {
  try {
    const days = JSON.parse(readFileSync(join(dir, HELD_RETENTION), 'utf-8')).retentionDays
    return typeof days === 'number' && days >= 1 ? days : null
  } catch {
    return null
  }
}

/**
 * Apply retention to files the main rows do not cover: accounts that are not signed in,
 * and old day dirs shared by every account. The signed-in account is pruned by row.
 */
export async function pruneInactiveRewind(nowMs: number, retentionDays: number): Promise<void> {
  const root = rewindRoot()
  const names = await readdir(root).catch(() => [] as string[])
  const account = getRewindAccount()
  const active = account ? rewindAccountDir(account) : null
  let longestDays = retentionDays
  for (const name of names.filter((n) => ACCOUNT_DIR_RE.test(n))) {
    const dir = join(root, name)
    const days = heldRetentionDays(dir) ?? retentionDays
    longestDays = Math.max(longestDays, days)
    if (dir === active) continue
    const cutoff = retentionCutoff(nowMs, days)
    await pruneHeldRows(dir, cutoff)
    const dayNames = await readdir(dir).catch(() => [] as string[])
    for (const day of dayNames.filter((n) => DAY_DIR_RE.test(n))) {
      await pruneDayDir(join(dir, day), cutoff)
    }
  }
  // Their owner is only known by row, so the longest retention applies.
  const cutoff = retentionCutoff(nowMs, longestDays)
  for (const day of names.filter((n) => DAY_DIR_RE.test(n))) {
    await pruneDayDir(join(root, day), cutoff)
  }
}

async function pruneHeldRows(dir: string, cutoffMs: number): Promise<void> {
  const unreadable = join(dir, UNREADABLE_DB)
  const age = (await stat(unreadable).catch(() => null))?.mtimeMs
  if (age !== undefined && age < cutoffMs) await rm(unreadable, { force: true, ...RETRY })
  if (!existsSync(join(dir, HELD_DB))) return
  try {
    pruneHeldRewindRows(join(dir, HELD_DB), cutoffMs)
  } catch (e) {
    console.warn('[rewind] could not prune kept history:', (e as Error).message)
  }
}

async function pruneDayDir(dir: string, cutoffMs: number): Promise<void> {
  const files = await readdir(dir).catch(() => [] as string[])
  for (const file of files.filter((f) => f.toLowerCase().endsWith('.jpg'))) {
    const path = join(dir, file)
    const ts = parseFrameTs(file) ?? (await stat(path).catch(() => null))?.mtimeMs
    if (ts !== undefined && ts < cutoffMs) await unlink(path).catch(() => undefined)
  }
  await rmdir(dir).catch(() => undefined) // only succeeds when it is empty
}
