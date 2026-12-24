import type { AxiosRequestConfig } from 'axios'
import { auth } from './firebase'
import { getCacheUid } from './persistentCache'
import { omiApi } from './apiClient'
import { cloudConversationDeletePath } from './conversations/cloudConversationDelete'
import { fetchAllMemories, deleteMemoriesPaced, listTruncatedFromResponse } from './memoriesBulk'
import { planRetention, memoryJunkBreakdown, type SweepConvo } from './retentionRules'
import { invalidateConversationsCache } from './pageCache'
import { getPreferences } from './preferences'
import type { CloudConversation } from './conversationTypes'

const SWEEP_INTERVAL_MS = 30 * 60 * 1000
const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms))

const PAGE_SIZE = 200

// These server presentation hints are omitted from the generated schema.
type RetentionConversation = CloudConversation & {
  transcription_wait?: string
  transcription_admission?: string
}

function finished(c: RetentionConversation): boolean {
  return (
    !!c &&
    typeof c.id === 'string' &&
    !!c.id.trim() &&
    c.status === 'completed' &&
    c.is_locked === false &&
    typeof c.created_at === 'string' &&
    Number.isFinite(Date.parse(c.created_at)) &&
    typeof c.started_at === 'string' &&
    typeof c.finished_at === 'string' &&
    Date.parse(c.finished_at) >= Date.parse(c.started_at) &&
    !!c.structured &&
    !c.summary_on_open &&
    !c.summary_retryable &&
    !c.recording &&
    !c.record_audio_partial &&
    c.capture_coverage !== 'incomplete' &&
    !c.processing_deferred &&
    !c.deferred &&
    (!c.processing_state || c.processing_state === 'none') &&
    (!c.tile_state || c.tile_state === 'done') &&
    !c.transcription_wait &&
    !c.transcription_admission &&
    !c.transcript_segments_compressed &&
    Array.isArray(c.transcript_segments)
  )
}

function empty(c: RetentionConversation): boolean {
  if (!finished(c)) return false
  const note = c.structured
  // Require the full note and attachment collections. An omitted field in
  // a projection is not evidence that the corresponding content is empty.
  return (
    c.transcript_segments?.length === 0 &&
    !c.conversation_audio &&
    !c.recording_pieces?.length &&
    !c.live_summary &&
    !c.client_processing &&
    !c.user_overview?.trim() &&
    !c.user_corrections?.length &&
    !c.external_data &&
    !c.apps_results?.length &&
    !c.plugins_results?.length &&
    !c.excluded_speakers?.length &&
    !note.note_claims?.length &&
    [note.title, note.overview, note.gist].every(
      (value) => typeof value === 'string' && !value.trim()
    ) &&
    [
      c.audio_files,
      c.photos,
      note.sections,
      note.action_items,
      note.events,
      note.insights,
      note.participants
    ].every((items) => Array.isArray(items) && items.length === 0)
  )
}

function segmentText(segments?: { text: string }[] | null): string {
  if (!Array.isArray(segments) || !segments.every((s) => typeof s?.text === 'string')) return ''
  return segments
    .map((s) => s.text)
    .join(' ')
    .trim()
    .replace(/\s+/g, ' ')
}

async function loadConvos(): Promise<SweepConvo[]> {
  const response = await omiApi.get<CloudConversation[]>('/v1/conversations', {
    params: { limit: PAGE_SIZE, offset: 0 }
  })
  const list = response.data
  if (
    response.status !== 200 ||
    !Array.isArray(list) ||
    list.length === 0 ||
    listTruncatedFromResponse(response) ||
    (list.length < PAGE_SIZE &&
      (response.headers?.['x-omi-has-more'] === 'true' || response.headers?.['x-omi-next-cursor']))
  )
    throw new Error('Incomplete conversation list during cleanup')

  const cloud = new Map(list.map((c) => [c.id, c]))
  const out: SweepConvo[] = []
  for (const c of cloud.values()) {
    if (empty(c)) out.push({ id: c.id, source: 'cloud', text: '' })
  }

  // A done outbox row can still point to a processing conversation. Keep the
  // local transcript until the server actually returns the finished copy.
  for (const c of await window.omi.listLocalConversations()) {
    const peer = c.cloudId && cloud.get(c.cloudId)
    if (
      c.kind !== 'recording' ||
      c.syncState !== 'done' ||
      !peer ||
      !finished(peer) ||
      !Number.isFinite(c.startedAt) ||
      !Number.isFinite(c.endedAt) ||
      c.endedAt <= c.startedAt ||
      typeof c.transcript !== 'string'
    )
      continue
    const text = c.transcript.trim().replace(/\s+/g, ' ')
    if (!text || segmentText(peer.transcript_segments) !== text || segmentText(c.segments) !== text)
      continue
    out.push({ id: c.id, source: 'local', kind: c.kind, text: c.transcript })
  }
  return out
}

// Delete conversations paced under the rate cap (live mode only).
async function deleteConvosPaced(
  localIds: string[],
  cloudIds: string[],
  canSend: () => boolean
): Promise<number> {
  const config: AxiosRequestConfig & { __canSend: () => boolean; __noRetry: boolean } = {
    __canSend: canSend,
    __noRetry: true
  }
  let n = 0
  for (const id of localIds) {
    if (!canSend()) return n
    try {
      await window.omi.deleteLocalConversation(id)
      n++
    } catch (e) {
      console.warn('[retention] local convo delete failed:', id, (e as Error).message)
    }
    await sleep(200)
  }
  for (const id of cloudIds) {
    if (!canSend()) return n
    try {
      // status_poll reads the full detail without starting on-open processing.
      const detail = await omiApi.get<CloudConversation>(`/v1/conversations/${id}`, {
        params: { status_poll: 1 }
      })
      if (
        detail.status === 200 &&
        !listTruncatedFromResponse(detail) &&
        detail.data?.id === id &&
        empty(detail.data) &&
        canSend()
      ) {
        await omiApi.delete(cloudConversationDeletePath(id), config)
        n++
      }
    } catch (e) {
      console.warn('[retention] cloud convo delete failed:', id, (e as Error).message)
    }
    await sleep(1100) // stay under the per-hour cap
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
  if ((mode !== 'live' && mode !== 'dry-run') || running) return
  // A scheduled pass only earns its cost in 'live' mode, where it actually deletes
  // something. In 'dry-run' the entire pass — a full `/v3/memories` page-through plus
  // 200 conversations — ends at a console.log, and `retentionMode` is optional, so
  // EVERY default install was paying that 48x/day to write a line into a DevTools
  // console that is not open. Dry-run is a preview the user asks for (RewindTab's
  // Preview button passes 'manual'), not a background job.
  if (trigger === 'scheduled' && mode !== 'live') return
  const owner = auth.currentUser
  if (!owner?.uid || owner.uid !== getCacheUid()) return
  const sameOwner = (): boolean => auth.currentUser === owner && getCacheUid() === owner.uid
  running = true
  try {
    const [convos, memories] = await Promise.all([
      loadConvos(),
      fetchAllMemories({ requireComplete: true })
    ])
    if (!sameOwner() || memories.some((m) => m.uid !== owner.uid)) return
    const plan = planRetention(convos, memories)
    const counts = {
      convos: plan.localConvoIds.length + plan.cloudConvoIds.length,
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
        `[retention] DRY-RUN would remove ${counts.convos} convos ` +
          `(${plan.localConvoIds.length} local, ${plan.cloudConvoIds.length} cloud), ` +
          `${counts.memories} memories — ` +
          `${memBreakdown.screenSynth} screen-synth, ${memBreakdown.appIndex} app-index, ` +
          `${memBreakdown.meta} meta, ${memBreakdown.duplicate} duplicate\n` +
          `Sample memories that would be deleted:\n${sampleLines}`
      )
      return
    }

    // mode === 'live'
    const canSend = (): boolean => sameOwner() && getPreferences().retentionMode === 'live'
    const convoN = await deleteConvosPaced(plan.localConvoIds, plan.cloudConvoIds, canSend)
    const memRes = await deleteMemoriesPaced(
      plan.memoryIds,
      () => {},
      () => !canSend()
    )
    if (!canSend()) return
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
