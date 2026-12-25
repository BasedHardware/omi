// Time spent per app, read from the saved Rewind frames. Takes the database as an
// argument (like taskStore.ts) so the SQL runs under plain-node vitest.
import type { TaskStoreDb } from './taskStore'

/** Longest wait between two frames of one unbroken stretch: an unchanged screen is
 *  saved again after KEYFRAME_ANCHOR_MS (30 s), at the next capture tick (10 s at the
 *  slowest setting). A longer wait means capture was paused (idle, locked, excluded). */
const MAX_FRAME_GAP_MS = 45_000
/** What a frame counts for when nothing followed it in time. */
const LONE_FRAME_MS = 1_000

export type RewindAppTime = {
  app: string
  count: number
  activeMs: number
  firstSeen: number
  lastSeen: number
}

/** Per-app time in [from, to), longest first. A frame lasts until the next one, because
 *  frames of an unchanged screen are skipped and so cannot simply be counted. */
export function rewindAppTimeOn(d: TaskStoreDb, from: number, to: number): RewindAppTime[] {
  return d
    .prepare(
      `SELECT app, COUNT(*) AS count, MIN(ts) AS firstSeen, MAX(ts) AS lastSeen,
              SUM(CASE WHEN gap <= ? THEN gap ELSE ? END) AS activeMs
         FROM (SELECT app, ts, LEAD(ts) OVER (ORDER BY ts) - ts AS gap
                 FROM rewind_frames WHERE ts >= ? AND ts < ?)
        WHERE app IS NOT NULL AND app != ''
        GROUP BY app
        ORDER BY activeMs DESC`
    )
    .all(MAX_FRAME_GAP_MS, LONE_FRAME_MS, from, to) as RewindAppTime[]
}
