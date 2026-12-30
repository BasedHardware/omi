import { readdir, stat } from 'fs/promises'
import { join } from 'path'
import { DAY_DIR_RE, realSubdirs, rewindAccountDir, rewindRoot } from './paths'
import { emptyRewindTrash, finishErase } from './eraseHistory'
import { removeRewindFrame } from './frameFile'
import { hasHeldRewind, reason } from './heldFile'
import { getRewindAccount, getRewindAccountEpoch } from './rewindAccount'
import { rewindImagePathsBetween } from '../ipc/db'
import {
  selectOrphanFiles,
  deriveKeepSetWindow,
  parseFrameTs,
  ORPHAN_GRACE_MS,
  type SweepFile
} from './orphanSelection'

/**
 * Windows-specific durability sweep. Each Rewind frame is written as a JPEG
 * (writeFileSync) and THEN its DB row is inserted (insertRewindFrame). A crash
 * between those two steps orphans the file forever — no DB row ever references it,
 * so retention never deletes it and it wastes disk. (macOS has no equivalent: its
 * capture is in-process and it only does DB-row-driven retention.)
 *
 * This finds `<tsMs>.jpg` files under each day dir of the signed-in account with no
 * matching DB row and deletes the ones old enough that they can't be an in-flight insert. Pure
 * selection logic lives in orphanSelection.ts.
 */

/** How often the runner sweeps after the startup pass. */
const SWEEP_INTERVAL_MS = 6 * 60 * 60 * 1000 // every 6h
/** Delay the first sweep so it never competes with launch. */
const SWEEP_STARTUP_DELAY_MS = 60_000

async function sweepDayDir(dir: string, nowMs: number, epoch: number): Promise<number> {
  let entries: string[]
  try {
    entries = await readdir(dir)
  } catch {
    return 0 // dir vanished between listing and read — nothing to do
  }
  const jpgs = entries.filter((e) => e.toLowerCase().endsWith('.jpg'))
  if (jpgs.length === 0) return 0

  const files: SweepFile[] = []
  for (const filename of jpgs) {
    const fullPath = join(dir, filename)
    try {
      const st = await stat(fullPath)
      files.push({ filename, fullPath, mtimeMs: st.mtimeMs })
    } catch {
      /* file vanished — skip */
    }
  }

  // Bound the keep-set query by the ACTUAL file timestamps (padded a day each
  // side), never the dir's local-midnight name — otherwise a DST/TZ offset change
  // between capture and sweep pushes a frame's ts past local-midnight+24h and its
  // still-valid DB row falls outside a name-derived window, false-deleting the file.
  const tsValues = files.map((f) => parseFrameTs(f.filename)).filter((n): n is number => n != null)
  const win = deriveKeepSetWindow(tsValues)
  if (!win) return 0 // no parseable frame ts → nothing to bound; skip the query
  // After an account change the rows are another account's and say nothing about these files.
  if (epoch !== getRewindAccountEpoch()) return 0
  const dbImagePaths = new Set(rewindImagePathsBetween(win.fromMs, win.toMs))
  const orphans = selectOrphanFiles({ files, dbImagePaths, nowMs, graceMs: ORPHAN_GRACE_MS })
  let removed = 0
  for (const p of orphans) {
    try {
      await removeRewindFrame(rewindRoot(), p)
      removed++
    } catch {
      /* best-effort: file may already be gone */
    }
  }
  return removed
}

/** One full sweep across the signed-in account's day dirs. Returns the number of orphaned files deleted. */
export async function sweepOrphanedFramesOnce(nowMs = Date.now()): Promise<number> {
  const account = getRewindAccount()
  if (account === null || hasHeldRewind(account)) return 0
  const epoch = getRewindAccountEpoch()
  const root = rewindAccountDir(account)
  const dayNames = (await realSubdirs(root)).filter((n) => DAY_DIR_RE.test(n))
  let total = 0
  for (const day of dayNames) total += await sweepDayDir(join(root, day), nowMs, epoch)
  return total
}

export function startOrphanSweep(): void {
  const run = (): void => {
    void finishErase(null)
      .catch((e) => console.warn('[rewind] an earlier erase is not finished:', reason(e)))
      .then(emptyRewindTrash)
    void sweepOrphanedFramesOnce()
      .then((n) => {
        if (n > 0) console.log(`[rewind] orphan sweep removed ${n} stale JPEG(s)`)
      })
      .catch((e) => console.warn('[rewind] orphan sweep failed:', e))
  }
  setTimeout(run, SWEEP_STARTUP_DELAY_MS)
  setInterval(run, SWEEP_INTERVAL_MS)
}
