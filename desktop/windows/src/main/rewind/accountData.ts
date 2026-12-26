// What happens to Rewind history when the account changes.
//
//   - Sign-out by the person: history is erased, rows and files (eraseHistory.ts).
//   - Anything else (an expired session, then another account): history is kept for its
//     owner. The rows wait in held.db inside the owner's dir, and the files stay there.
//     Recordings that were not uploaded yet are kept too (ipc/keptRecordings.ts).
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'fs'
import { readdir, rm, rmdir, stat } from 'fs/promises'
import { join, sep } from 'path'
import {
  allRewindImagePaths,
  holdRewindRows,
  pruneHeldRewindRows,
  restoreRewindRows,
  wipeUserData
} from '../ipc/db'
import { announceRewindSettings, getRewindSettings, updateRewindSettings } from './captureService'
import { eraseHistory, finishErase } from './eraseHistory'
import { removeRewindFrame } from './frameFile'
import { HELD_DB, hasHeld, reason, unreadableFiles, usableHeldFile } from './heldFile'
import { parseFrameTs } from './orphanSelection'
import {
  ACCOUNT_DIR_RE,
  DAY_DIR_RE,
  realSubdirs,
  rewindAccountDir,
  rewindAccountsPrefix,
  rewindRoot
} from './paths'
import { getRewindAccount, getRewindAccountEpoch } from './rewindAccount'
import { retentionCutoff } from './retentionSelection'

export type AccountChange = 'sign-out' | 'switch'

/** The owner's "Keep history for" setting while they are away: the next account may
 *  change its own. */
const HELD_RETENTION = 'held-retention.json'
const RETRY = { maxRetries: 5, retryDelay: 100 }
/** A long history is restored in steps, so the app stays responsive. */
const RESTORE_ROWS = 50
const RESTORE_PAUSE_MS = 20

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
  if (change === 'sign-out') return eraseHistory(uid, wipeUserData)
  // Rows a sign-out could not erase are not kept for later.
  if (await finishErase(null, wipeUserData)) return
  if (uid) hold(uid)
  await wipeUserData(uid ?? undefined)
}

function hold(uid: string): void {
  const dir = rewindAccountDir(uid)
  const hasRows = allRewindImagePaths().length > 0
  if (!hasRows && !existsSync(dir)) return
  mkdirSync(dir, { recursive: true })
  // A setting that was not given back yet is still theirs: the current one is not.
  if (heldRetentionDays(dir) === null || givenBack.has(dir)) {
    const { retentionDays } = getRewindSettings()
    writeFileSync(join(dir, HELD_RETENTION), JSON.stringify({ retentionDays }), 'utf-8')
    givenBack.delete(dir)
  }
  if (!hasRows) return
  usableHeldFile(dir)
  holdRewindRows(join(dir, HELD_DB), dir + sep, rewindAccountsPrefix())
}

/** Dirs whose setting is back with its owner while the note about it could not be deleted. */
const givenBack = new Set<string>()

/** Bring back the history that was kept for `uid`, if any. Stops when the account changes:
 *  the file stays until every row is back, and the next sign-in goes on. */
export async function restoreAccountData(uid: string): Promise<void> {
  const dir = rewindAccountDir(uid)
  const days = heldRetentionDays(dir)
  if (days !== null) {
    if (!givenBack.has(dir)) {
      updateRewindSettings({ ...getRewindSettings(), retentionDays: days })
      announceRewindSettings()
      givenBack.add(dir)
    }
    rmSync(join(dir, HELD_RETENTION), { force: true, ...RETRY })
    givenBack.delete(dir)
  }
  const file = usableHeldFile(dir)
  if (!file) return
  const epoch = getRewindAccountEpoch()
  let last: number | null = 0
  while (epoch === getRewindAccountEpoch()) {
    last = restoreRewindRows(file, last, RESTORE_ROWS, dir + sep, rewindAccountsPrefix())
    if (last === null) return rmSync(file, { force: true, ...RETRY })
    await new Promise((r) => setTimeout(r, RESTORE_PAUSE_MS))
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
 * and old day dirs shared by every account. The signed-in account is pruned by row, and
 * here too while some of its rows are not back yet. The setting belongs to the signed-in
 * account, so the pass starts over when that changes.
 */
export async function pruneInactiveRewind(nowMs: number): Promise<void> {
  while (!(await prunePass(nowMs, getRewindAccountEpoch())));
}

/** False when the account changed before every dir was matched with its setting. */
async function prunePass(nowMs: number, epoch: number): Promise<boolean> {
  const root = rewindRoot()
  const { retentionDays } = getRewindSettings()
  const account = getRewindAccount()
  const active = account ? rewindAccountDir(account) : null
  const names = await realSubdirs(root)
  let longestDays = retentionDays
  for (const name of names.filter((n) => ACCOUNT_DIR_RE.test(n))) {
    if (epoch !== getRewindAccountEpoch()) return false
    const dir = join(root, name)
    const days = (dir !== active && heldRetentionDays(dir)) || retentionDays
    longestDays = Math.max(longestDays, days)
    if (dir === active && !hasHeld(dir)) continue
    const cutoff = retentionCutoff(nowMs, days)
    await pruneHeldRows(dir, cutoff)
    for (const day of (await realSubdirs(dir)).filter((n) => DAY_DIR_RE.test(n))) {
      await pruneDayDir(join(dir, day), cutoff)
    }
  }
  // Their owner is only known by row, so the longest retention applies.
  const cutoff = retentionCutoff(nowMs, longestDays)
  for (const day of names.filter((n) => DAY_DIR_RE.test(n))) {
    await pruneDayDir(join(root, day), cutoff)
  }
  return true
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
