import { readdir, stat, readFile } from 'fs/promises'
import { join } from 'path'
import { nativeImage } from 'electron'
import { DAY_DIR_RE, realSubdirs, rewindAccountDir } from './paths'
import { isRewindWaiting } from './heldFile'
import { getRewindAccount, getRewindAccountEpoch } from './rewindAccount'
import { rewindImagePathsBetween, insertRewindFrame } from '../ipc/db'
import { deriveKeepSetWindow, parseFrameTs } from './orphanSelection'
import { selectFramesToReindex, type DiskFrameFile } from './rebuildSelection'
import { signalRewindOcrPending } from './ocrService'

/**
 * Windows-specific recovery: re-create `rewind_frames` rows from the JPEGs still on
 * disk. macOS has a live `rebuildFromVideoFiles` reached from its recovery banner;
 * Windows had NO analog — the orphan sweep only ever DELETES unreferenced files, it
 * never re-associates them. So after a whole-DB reset/recovery (PR2b) wiped
 * rewind_frames, every surviving `<userData>/rewind/<account>/<day>/<ts>.jpg` became
 * unreachable garbage the sweep would eventually delete, even though the pixels are
 * intact. This closes that gap: for each JPEG with no row, INSERT one with
 * `indexed=0` so the EXISTING OCR backfill (ocrService.ts) re-OCRs it.
 *
 * Only the signed-in account's dir is read. Day dirs from before accounts had their own
 * are left alone, because nothing on disk says whose they are.
 *
 * Strictly additive and non-destructive:
 *  - Only INSERTs. Never deletes a file (that's the orphan sweep's job) and never
 *    overwrites an existing row (skip-existing guard in selectFramesToReindex).
 *  - Idempotent — a second run finds the rows it just made and inserts nothing.
 *  - Fail-open per entry — an unreadable dir/file or an undecodable JPEG is skipped,
 *    never crashing the rebuild.
 *  - No phantom frames — a row is only created for a file that actually decodes as a
 *    JPEG (nativeImage, same validation the capture path uses).
 *  - Bounded — processes one day dir at a time; never loads every path across the
 *    whole history into memory at once.
 *
 * Pure selection lives in rebuildSelection.ts.
 */

async function rebuildDayDir(dir: string, epoch: number): Promise<number> {
  let entries: string[]
  try {
    entries = await readdir(dir)
  } catch {
    return 0 // dir vanished between listing and read — nothing to do
  }
  const jpgs = entries.filter((e) => e.toLowerCase().endsWith('.jpg'))
  if (jpgs.length === 0) return 0

  const files: DiskFrameFile[] = []
  for (const filename of jpgs) {
    const fullPath = join(dir, filename)
    try {
      const st = await stat(fullPath)
      files.push({ filename, fullPath, mtimeMs: st.mtimeMs })
    } catch {
      /* file vanished — skip */
    }
  }
  if (files.length === 0) return 0

  // Bound the "already has a row" query by each file's EFFECTIVE ts (filename ts, or
  // mtime when the name doesn't parse) padded a day each side — the same DST/TZ-safe
  // windowing the orphan sweep uses, extended to cover mtime-derived rows so a
  // previously-rebuilt stray file is still recognised as already-rowed on re-run.
  const effectiveTs = files.map((f) => parseFrameTs(f.filename) ?? f.mtimeMs)
  const win = deriveKeepSetWindow(effectiveTs)
  if (!win) return 0 // no files to bound (all stats failed) — nothing to do
  if (epoch !== getRewindAccountEpoch()) return 0
  const dbImagePaths = new Set(rewindImagePathsBetween(win.fromMs, win.toMs))

  const targets = selectFramesToReindex({ files, dbImagePaths })
  let inserted = 0
  for (const t of targets) {
    try {
      const buf = await readFile(t.fullPath)
      if (epoch !== getRewindAccountEpoch()) break
      // Decode-validate: a row must never be created for a file that isn't a
      // readable image, so a stray non-JPEG never becomes a phantom frame. This
      // also yields the real dimensions the frame viewer needs (the OCR backfill
      // only fills text, never width/height).
      const image = nativeImage.createFromBuffer(buf)
      if (image.isEmpty()) continue
      const { width, height } = image.getSize()
      insertRewindFrame({
        ts: t.ts,
        app: '',
        windowTitle: '',
        processName: '',
        ocrText: '',
        imagePath: t.fullPath,
        width,
        height,
        indexed: 0 // let the existing OCR backfill re-index it
      })
      inserted++
    } catch {
      /* unreadable file — fail-open, skip this entry */
    }
  }
  return inserted
}

// Single-flight guard. A rebuild snapshots each day dir's existing image paths and
// THEN inserts the missing rows; two rebuilds overlapping would share the same
// pre-insert snapshot and each insert the same orphans → duplicate rows (the exact
// corruption this feature undoes). A call made WHILE a rebuild is in flight joins
// that run and returns its count instead of starting a second scan. It blocks only
// CONCURRENT runs — the ref is cleared on completion (success OR failure), so a
// later sequential re-run always runs fresh.
let inFlight: Promise<number> | null = null

/**
 * Re-create missing `rewind_frames` rows from the signed-in account's JPEGs on disk. Returns the number of rows inserted. Safe to call any time — it only fills
 * gaps (idempotent) — but it exists for the post-recovery case where rewind_frames
 * was wiped while the JPEGs survived. Single-flighted (see above).
 */
export function rebuildRewindIndexFromDisk(): Promise<number> {
  if (inFlight) return inFlight
  inFlight = runRebuild().finally(() => {
    inFlight = null
  })
  return inFlight
}

async function runRebuild(): Promise<number> {
  const account = getRewindAccount()
  // Rows on their way back carry the text: an empty row in their place would lose it.
  if (account === null || isRewindWaiting(account)) return 0
  const epoch = getRewindAccountEpoch()
  const root = rewindAccountDir(account)
  const dayNames = (await realSubdirs(root)).filter((n) => DAY_DIR_RE.test(n))
  let total = 0
  for (const day of dayNames) total += await rebuildDayDir(join(root, day), epoch)
  if (total > 0) {
    console.log(`[rewind] index rebuild inserted ${total} row(s) from disk`)
    // These rows are inserted indexed=0 for the OCR backlog sweep to re-OCR. The
    // sweep is gated on an in-memory "work pending" latch, so a producer other
    // than the capture hot path must arm it too — otherwise a rebuild triggered
    // while the sweep is idle (capture paused, backlog already drained) would sit
    // un-OCR'd until the next capture or restart.
    signalRewindOcrPending()
  }
  return total
}
