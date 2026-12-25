import { fetchAllMemories, deleteMemoriesPaced } from './memoriesBulk'
import { planRetention, memoryJunkBreakdown, type SweepConvo } from './retentionRules'
import { invalidateConversationsCache, isCompletedUpload } from './pageCache'
import { getPreferences } from './preferences'
import { captureOwner } from './ownerGuard'

const SWEEP_INTERVAL_MS = 30 * 60 * 1000
const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms))

// Cloud list rows can lack transcripts while locked or awaiting processing.
// Only local recordings are eligible for automatic cleanup.
type Candidate = SweepConvo & { cloudId: string; endedAt: number }

async function loadLocalConvos(): Promise<Candidate[]> {
  const out: Candidate[] = []
  try {
    const locals = await window.omi.listLocalConversations()
    for (const c of locals) {
      if (
        c.kind === 'recording' &&
        c.syncState === 'done' &&
        !c.title &&
        c.cloudId?.trim() &&
        c.startedAt > 0 &&
        c.endedAt > c.startedAt &&
        c.endedAt <= Date.now() &&
        isCompletedUpload(c.id, c.cloudId, c.transcript)
      ) {
        out.push({
          id: c.id,
          source: 'local',
          kind: c.kind,
          text: c.transcript,
          cloudId: c.cloudId,
          endedAt: c.endedAt
        })
      }
    }
  } catch (e) {
    console.warn('[retention] local conversations read failed:', (e as Error).message)
  }
  return out
}

async function deleteLocalConvosPaced(
  candidates: Candidate[],
  sameOwner: () => boolean
): Promise<number> {
  let n = 0
  for (const { id, cloudId, endedAt, text } of candidates) {
    if (!sameOwner()) break
    if (!isCompletedUpload(id, cloudId, text)) continue
    try {
      if (await window.omi.pruneSyncedRecording(id, cloudId, endedAt, text)) n++
    } catch (e) {
      console.warn('[retention] local convo delete failed:', id, (e as Error).message)
    }
    await sleep(200)
  }
  return n
}

let running = false

// Who asked for this pass. A 'scheduled' pass is the 30-minute background timer;
// a 'manual' pass is the user pressing Preview in Settings and waiting for output.
export type SweepTrigger = 'scheduled' | 'manual'

// One sweep pass: identify junk, then log (dry-run) or delete (live).
export async function runRetentionSweep(trigger: SweepTrigger = 'manual'): Promise<void> {
  const mode = getPreferences().retentionMode ?? 'dry-run'
  if (mode === 'off' || running) return
  // Only an explicit Preview should page through memories in dry-run mode.
  if (trigger === 'scheduled' && mode !== 'live') return
  const sameOwner = captureOwner()
  if (!sameOwner()) return
  running = true
  try {
    const [convos, memories] = await Promise.all([loadLocalConvos(), fetchAllMemories()])
    if (!sameOwner()) return
    const plan = planRetention(convos, memories)
    const counts = {
      convos: plan.localConvoIds.length,
      memories: plan.memoryIds.length
    }
    if (counts.convos === 0 && counts.memories === 0) return

    if (mode === 'dry-run') {
      const memBreakdown = memoryJunkBreakdown(memories)
      // Print the actual CONTENT of (up to 25 of) the memories that would be deleted
      // INLINE as readable lines (not a nested object that collapses to "Object" in
      // DevTools), so the user can read what they are before switching to live.
      const junkSet = new Set(plan.memoryIds)
      const sampleLines = memories
        .filter((m) => junkSet.has(m.id))
        .slice(0, 25)
        .map(
          (m, i) =>
            `  ${i + 1}. ${(m.content ?? '(no content)').replace(/\s+/g, ' ').slice(0, 200)}`
        )
        .join('\n')
      console.log(
        `[retention] DRY-RUN would remove ${counts.convos} local recordings, ` +
          `${counts.memories} memories — ` +
          `${memBreakdown.screenSynth} screen-synth, ${memBreakdown.appIndex} app-index, ` +
          `${memBreakdown.meta} meta, ${memBreakdown.duplicate} duplicate\n` +
          `Sample memories that would be deleted:\n${sampleLines}`
      )
      return
    }

    // mode === 'live'
    const ids = new Set(plan.localConvoIds)
    const convoN = await deleteLocalConvosPaced(
      convos.filter((c) => ids.has(c.id)),
      sameOwner
    )
    const memRes = await deleteMemoriesPaced(
      plan.memoryIds,
      () => {},
      () => !sameOwner()
    )
    console.log(
      `[retention] removed ${convoN} convos, ${memRes.deleted} memories (${memRes.failed} failed)`
    )
    invalidateConversationsCache()
  } catch (e) {
    console.warn('[retention] sweep failed:', (e as Error).message)
  } finally {
    running = false
  }
}

let started = false

// Start the periodic sweep once per app session (deferred past startup, then every
// 30 min). Each pass re-reads the mode, so the timer stays armed across a settings
// change and only does work while the user is in 'live' mode — no start/stop
// lifecycle to keep in sync with the preference.
export function maybeStartRetentionSweep(): void {
  if (started) return
  started = true
  setTimeout(() => void runRetentionSweep('scheduled'), 8000)
  setInterval(() => void runRetentionSweep('scheduled'), SWEEP_INTERVAL_MS)
}
