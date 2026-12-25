// What happens to Rewind history when the account changes.
//
//   - Sign-out by the person: history is erased, rows and files.
//   - Anything else (an expired session, then another account): history is kept for its
//     owner. The rows wait in held.db inside the owner's dir, and the files stay there.
//
// Nothing here deletes outside <userData>/rewind.
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  renameSync,
  rmSync,
  writeFileSync
} from 'fs'
import { mkdir, readdir, readFile, rename, rm, rmdir, stat, writeFile } from 'fs/promises'
import { basename, join, sep } from 'path'
import {
  allRewindImagePaths,
  deleteRewindRows,
  holdRewindRows,
  isHeldFileDamaged,
  pruneHeldRewindRows,
  restoreRewindRows,
  wipeUserData
} from '../ipc/db'
import { getRewindSettings, updateRewindSettings } from './captureService'
import { removeRewindFrame } from './frameFile'
import { parseFrameTs } from './orphanSelection'
import { ACCOUNT_DIR_RE, rewindAccountDir, rewindAccountsPrefix, rewindRoot } from './paths'
import { getRewindAccount, getRewindAccountEpoch } from './rewindAccount'
import { retentionCutoff } from './retentionSelection'

export type AccountChange = 'sign-out' | 'switch'

const HELD_DB = 'held.db'
/** A held.db that SQLite can no longer read, set aside so it blocks nobody. */
const UNREADABLE_RE = /^held-unreadable-\d+\.db$/
/** The owner's "Keep history for" setting: the next account may change its own. */
const HELD_RETENTION = 'held-retention.json'
/** Exists from the moment a person signs out until the rows are gone. */
const ERASE_PENDING = '.erase-pending'
const TRASH_RE = /^\.trash-/
const TRASH_LIST = 'files.json'
const DAY_DIR_RE = /^\d{4}-\d{2}-\d{2}$/
/** Windows refuses to move or delete a file another process still has open. */
const RETRY = { maxRetries: 5, retryDelay: 100 }
/** A long history is restored in steps, so the app stays responsive. */
const RESTORE_ROWS = 50
const RESTORE_PAUSE_MS = 20

/** Paths and file names stay out of the log. */
function reason(e: unknown): string {
  const { code, name } = e as NodeJS.ErrnoException
  return code ?? name ?? 'Error'
}

function unreadableFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).filter((n) => UNREADABLE_RE.test(n))
}

function hasHeld(dir: string): boolean {
  return existsSync(join(dir, HELD_DB)) || unreadableFiles(dir).length > 0
}

/** True while an account has files whose rows are not back in the main database. */
export function hasHeldRewind(uid: string): boolean {
  return hasHeld(rewindAccountDir(uid))
}

/** Refuse a request that does not name the account Rewind is working for. */
export function isAccountChange(uid: unknown, change: unknown): boolean {
  if (uid !== null && (typeof uid !== 'string' || !uid)) return false
  const account = getRewindAccount()
  if (uid !== null && account !== null && uid !== account) return false
  return change === 'sign-out' || (change === 'switch' && uid !== null)
}

/** Clear the local store for an account change. `uid` is the account that is leaving.
 *  Throws, with the rows still in place, when they cannot be kept or cleared. */
export async function clearAccountData(uid: string | null, change: AccountChange): Promise<void> {
  const root = rewindRoot()
  if (change === 'sign-out') {
    mkdirSync(root, { recursive: true })
    writeFileSync(join(root, ERASE_PENDING), '')
    try {
      await moveToTrash(uid, allRewindImagePaths())
    } catch (e) {
      console.warn('[rewind] could not erase every file yet:', reason(e))
    }
  } else if (uid && !existsSync(join(root, ERASE_PENDING))) {
    hold(uid)
  }
  await wipeUserData()
  rmSync(join(root, ERASE_PENDING), { force: true, ...RETRY })
  void emptyRewindTrash()
}

/** A sign-out that could not clear the rows is finished before anyone uses them again. */
export function finishPendingErase(): void {
  const marker = join(rewindRoot(), ERASE_PENDING)
  if (!existsSync(marker)) return
  deleteRewindRows()
  rmSync(marker, { force: true, ...RETRY })
}

/** `file`, unless it is damaged: then it is set aside and does not count. */
function usableHeldFile(dir: string): string | null {
  const file = join(dir, HELD_DB)
  if (!existsSync(file)) return null
  if (!isHeldFileDamaged(file)) return file
  renameSync(file, join(dir, `held-unreadable-${Date.now()}.db`))
  return null
}

function hold(uid: string): void {
  if (allRewindImagePaths().length === 0) return
  const dir = rewindAccountDir(uid)
  mkdirSync(dir, { recursive: true })
  usableHeldFile(dir)
  holdRewindRows(join(dir, HELD_DB), dir + sep, rewindAccountsPrefix())
  const { retentionDays } = getRewindSettings()
  writeFileSync(join(dir, HELD_RETENTION), JSON.stringify({ retentionDays }), 'utf-8')
}

/** Bring back the history that was kept for `uid`, if any. Stops when the account changes:
 *  the file stays until every row is back, and the next sign-in goes on. */
export async function restoreAccountData(uid: string): Promise<void> {
  const dir = rewindAccountDir(uid)
  const file = usableHeldFile(dir)
  if (!file) return
  const days = heldRetentionDays(dir)
  if (days !== null) updateRewindSettings({ ...getRewindSettings(), retentionDays: days })
  const epoch = getRewindAccountEpoch()
  let last: number | null = 0
  while (epoch === getRewindAccountEpoch()) {
    last = restoreRewindRows(file, last, RESTORE_ROWS)
    if (last === null) {
      rmSync(file, { force: true, ...RETRY })
      rmSync(join(dir, HELD_RETENTION), { force: true, ...RETRY })
      return
    }
    await new Promise((r) => setTimeout(r, RESTORE_PAUSE_MS))
  }
}

// The files are moved out of reach first and deleted in the background: a long history
// is tens of thousands of files. A quit in between is finished at the next launch.
let filling: string | null = null

async function moveToTrash(uid: string | null, imagePaths: string[]): Promise<void> {
  const dir = uid ? rewindAccountDir(uid) : null
  const elsewhere = imagePaths.filter((p) => !dir || !p.startsWith(dir + sep))
  const hasDir = dir !== null && existsSync(dir)
  if (elsewhere.length === 0 && !hasDir) return
  const trash = join(rewindRoot(), `.trash-${Date.now()}`)
  filling = basename(trash)
  try {
    await mkdir(trash, { recursive: true })
    await writeTrashList(trash, elsewhere)
    if (!hasDir) return
    for (const name of [HELD_DB, HELD_RETENTION, ...unreadableFiles(dir)]) {
      await rm(join(dir, name), { force: true, ...RETRY })
    }
    const stuck = await moveAside(dir, join(trash, 'account'))
    if (stuck.length > 0) await writeTrashList(trash, [...elsewhere, ...stuck])
  } finally {
    filling = null
  }
}

/** Move a dir, or file by file when something in it is open. Returns what did not move. */
async function moveAside(from: string, to: string): Promise<string[]> {
  try {
    await rename(from, to)
    return []
  } catch {
    await mkdir(to, { recursive: true })
  }
  const stuck: string[] = []
  for (const entry of await readdir(from, { withFileTypes: true })) {
    const path = join(from, entry.name)
    if (entry.isDirectory()) stuck.push(...(await moveAside(path, join(to, entry.name))))
    else await rename(path, join(to, entry.name)).catch(() => stuck.push(path))
  }
  return stuck
}

async function writeTrashList(trash: string, files: string[]): Promise<void> {
  const list = join(trash, TRASH_LIST)
  await writeFile(`${list}.tmp`, JSON.stringify(files), 'utf-8')
  await rename(`${list}.tmp`, list)
}

let emptying: Promise<void> = Promise.resolve()

/** Finish deleting history that was erased at sign-out. One pass at a time. */
export function emptyRewindTrash(): Promise<void> {
  emptying = emptying.then(emptyTrashOnce)
  return emptying
}

async function emptyTrashOnce(): Promise<void> {
  const names = await readdir(rewindRoot()).catch(() => [] as string[])
  for (const name of names.filter((n) => TRASH_RE.test(n) && n !== filling)) {
    const trash = join(rewindRoot(), name)
    try {
      await rm(join(trash, 'account'), { recursive: true, force: true, ...RETRY })
      const failed = await removeListed(trash)
      if (failed.length > 0) await writeTrashList(trash, failed)
      else await rm(trash, { recursive: true, force: true, ...RETRY })
    } catch (e) {
      console.warn('[rewind] could not finish erasing history yet:', reason(e))
    }
  }
}

/** Returns the files that are still there and can be tried again. */
async function removeListed(trash: string): Promise<string[]> {
  const list = await readFile(join(trash, TRASH_LIST), 'utf-8').catch((e) => {
    if (e.code === 'ENOENT') return '[]'
    throw e
  })
  const files = JSON.parse(list) as string[]
  const failed: string[] = []
  for (let i = 0; i < files.length; i += 50) {
    await Promise.all(
      files.slice(i, i + 50).map((f) =>
        removeRewindFrame(rewindRoot(), f).catch((e: NodeJS.ErrnoException) => {
          // No code: a path outside the folder, never to be deleted.
          if (e.code && e.code !== 'ENOENT') failed.push(f)
        })
      )
    )
  }
  return failed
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
 * and old day dirs shared by every account. The signed-in account is pruned by row, and
 * here too while some of its rows are not back yet.
 */
export async function pruneInactiveRewind(nowMs: number, retentionDays: number): Promise<void> {
  const root = rewindRoot()
  const names = await subdirs(root)
  const account = getRewindAccount()
  const active = account ? rewindAccountDir(account) : null
  let longestDays = retentionDays
  for (const name of names.filter((n) => ACCOUNT_DIR_RE.test(n))) {
    const dir = join(root, name)
    const days = heldRetentionDays(dir) ?? retentionDays
    longestDays = Math.max(longestDays, days)
    if (dir === active && !hasHeld(dir)) continue
    const cutoff = retentionCutoff(nowMs, days)
    await pruneHeldRows(dir, cutoff)
    for (const day of (await subdirs(dir)).filter((n) => DAY_DIR_RE.test(n))) {
      await pruneDayDir(join(dir, day), cutoff)
    }
  }
  // Their owner is only known by row, so the longest retention applies.
  const cutoff = retentionCutoff(nowMs, longestDays)
  for (const day of names.filter((n) => DAY_DIR_RE.test(n))) {
    await pruneDayDir(join(root, day), cutoff)
  }
}

/** Real dirs only: a link could lead out of the folder. */
async function subdirs(dir: string): Promise<string[]> {
  const entries = await readdir(dir, { withFileTypes: true }).catch(() => [])
  return entries.filter((e) => e.isDirectory()).map((e) => e.name)
}

async function pruneHeldRows(dir: string, cutoffMs: number): Promise<void> {
  try {
    const file = join(dir, HELD_DB)
    if (existsSync(file)) pruneHeldRewindRows(file, cutoffMs)
    for (const name of unreadableFiles(dir)) {
      const path = join(dir, name)
      if ((await stat(path)).mtimeMs < cutoffMs) await rm(path, { force: true, ...RETRY })
    }
  } catch (e) {
    console.warn('[rewind] could not prune kept history:', reason(e))
    try {
      usableHeldFile(dir)
    } catch {
      /* in use: the next pass tries again */
    }
  }
}

async function pruneDayDir(dir: string, cutoffMs: number): Promise<void> {
  const files = await readdir(dir).catch(() => [] as string[])
  for (const file of files.filter((f) => f.toLowerCase().endsWith('.jpg'))) {
    const path = join(dir, file)
    const ts = parseFrameTs(file) ?? (await stat(path).catch(() => null))?.mtimeMs
    if (ts !== undefined && ts < cutoffMs) {
      await removeRewindFrame(rewindRoot(), path).catch(() => undefined)
    }
  }
  await rmdir(dir).catch(() => undefined) // only succeeds when it is empty
}
