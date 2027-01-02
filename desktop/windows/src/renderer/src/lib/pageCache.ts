import type { Conversation, MergeConversationsResponse } from './omiApi.generated'
import type { NextPage } from './conversations/cloudPages'
import { readPersistedCache, writePersistedCache } from './persistentCache'

export type ConversationRow = {
  id: string
  title: string
  /** Topic emoji from the backend's structured summary (macOS parity). Undefined
   *  when none / still processing. */
  emoji?: string
  subtitle: string
  preview: string
  source: 'cloud' | 'local'
  // For local rows: distinguishes captured recordings from saved Omi chats so
  // the list can badge them differently. Undefined for cloud rows.
  localKind?: 'recording' | 'chat'
  // For local recording rows in the sync outbox: 'pending' (queued/in-flight/
  // unconfirmed) or 'failed'. Undefined for chats, cloud rows, and legacy
  // local-only rows (those show the "Not synced" badge instead).
  // 'done' is a copy whose cloud conversation is not loaded.
  sync?: 'pending' | 'failed' | 'done'
  // True for optimistic placeholder rows shown immediately on finalize (titled
  // client-side, dropped once the backend's real conversation arrives).
  pending?: boolean
  // --- Track 4: folders / starred (cloud rows only) ---
  // Starred flag + folder assignment from the backend Conversation. Undefined for
  // local-only/chat rows (they have no backend id, so can't be starred/filed —
  // the star/folder/merge actions are gated to cloud rows; see filtering.ts).
  starred?: boolean
  folderId?: string | null
  sortAt: number
}

// Keep the admission across list/detail navigation, never across sign-out.
// The list owns the timer. No copy of the source rows is needed.
export type ConversationMerge = {
  uid: string | null
  ids: string[]
  through: number
  admission: Promise<MergeConversationsResponse | null>
  legacyPolls: number
  settled: boolean
}

export const conversationsCache = {
  merge: null as ConversationMerge | null,
  // A subsequent refresh can undo a completed merge even on an older page.
  mergeThrough: undefined as number | undefined,
  rows: null as ConversationRow[] | null,
  error: null as string | null,
  loaded: false,
  // Where the next older cloud page starts: null when `rows` holds every one of them,
  // undefined when that is unknown (a cold-start snapshot).
  next: undefined as NextPage | null | undefined
}

// Persist at most this many rows to the per-uid cold-start snapshot — enough to
// fill the first screen instantly on the next launch; revalidation loads the rest.
const CONV_PERSIST_CAP = 200
const CONV_SURFACE = 'conversations'
// Set once hydrateConversationsFromDisk has run this session; reset on
// invalidate so the next account re-hydrates from its own (post-teardown) state.
let hydratedConversations = false

// Readers that only want the CONTENT of the cache (the Hub's stat ribbon counts
// conversations off it). The Conversations page owns the fetch; this lets another
// surface observe the result instead of firing a second identical request.
const cacheSubscribers = new Set<(rows: ConversationRow[]) => void>()

// Outbox "done" only means the server accepted the upload. Never infer
// transcription completion from that state or from a persisted list snapshot.
// These list-only presentation fields are omitted from the generated schema.
type CloudRow = Conversation & {
  home_step?: string
  transcription_wait?: string
  transcription_admission?: string
  audio_pending?: boolean
  audio_processing?: boolean
}
const completedUploads = new Map<string, { session: string; text: string }>()

export function isCompletedUpload(id: string, cloudId: string, transcript: string): boolean {
  if (!conversationsCache.loaded || conversationsCache.error) return false
  const peer = completedUploads.get(cloudId)
  // The recorder includes interim words in the local copy. They may never
  // have made it into the final segments the server accepted.
  const text = transcript
    .replace(/^(Microphone|System audio):\n/gm, '')
    .replace(/\s+/g, ' ')
    .trim()
  return !!text && peer?.session === id && peer.text === text
}

export function clearCompletedUploads(): void {
  completedUploads.clear()
}

/** Write the loaded rows and notify observers. The single write path for the cache. */
export function publishConversationsCache(rows: ConversationRow[], cloud?: CloudRow[]): void {
  if (cloud) {
    clearCompletedUploads()
    for (const c of cloud) {
      const session = c.external_data?.from_segments_client_session_id
      if (
        typeof session === 'string' &&
        session &&
        c.source === 'desktop' &&
        c.status === 'completed' &&
        c.client_platform === 'windows' &&
        c.finished_at &&
        c.started_at &&
        Date.parse(c.finished_at) > Date.parse(c.started_at) &&
        (c.tile_state == null || c.tile_state === 'done') &&
        (c.home_step == null || c.home_step === 'ready' || c.home_step === 'noise') &&
        c.transcription_wait == null &&
        c.transcription_admission == null &&
        !c.audio_pending &&
        !c.audio_processing &&
        !c.record_audio_partial &&
        c.is_locked === false &&
        !c.recording &&
        !c.discarded &&
        !c.deferred &&
        !c.processing_deferred &&
        (c.processing_state == null || c.processing_state === 'none') &&
        Array.isArray(c.transcript_segments) &&
        c.transcript_segments.every((s) => typeof s?.text === 'string')
      ) {
        const text = c.transcript_segments
          .map((s) => s.text)
          .join(' ')
          .replace(/\s+/g, ' ')
          .trim()
        if (text && text.split(' ').length < 5) completedUploads.set(c.id, { session, text })
      }
    }
  }
  conversationsCache.rows = rows
  conversationsCache.loaded = true
  // Mirror the canonical default-view list to the per-uid cold-start snapshot so
  // the next launch paints it instantly (see hydrateConversationsFromDisk).
  // Optimistic "pending" placeholders are transient, so they're excluded.
  // Best-effort and bounded.
  writePersistedCache(CONV_SURFACE, rows.filter((r) => !r.pending).slice(0, CONV_PERSIST_CAP))
  cacheSubscribers.forEach((cb) => cb(rows))
}

// Cold-start hydration: seed the in-memory cache from the per-uid snapshot on the
// first mount of the session so the Conversations list paints last-known rows
// immediately instead of a spinner. `loaded` stays false, so the revalidating
// fetch still runs (silently — see the Conversations mount effect). Runs at
// component-mount time (not module load) so the signed-in uid is already set.
export function hydrateConversationsFromDisk(): void {
  if (hydratedConversations) return
  hydratedConversations = true
  if (conversationsCache.rows !== null) return
  const persisted = readPersistedCache<ConversationRow>(CONV_SURFACE)
  if (persisted && persisted.length > 0) conversationsCache.rows = persisted
}

export function subscribeConversationsCache(cb: (rows: ConversationRow[]) => void): () => void {
  cacheSubscribers.add(cb)
  return () => {
    cacheSubscribers.delete(cb)
  }
}

// Notify a mounted Conversations list that the local store changed so it can
// refresh in real time (e.g. while an Omi chat is being saved) without waiting
// for a remount. Subscribers should re-read local conversations only.
const subscribers = new Set<() => void>()

export function subscribeConversations(cb: () => void): () => void {
  subscribers.add(cb)
  return () => {
    subscribers.delete(cb)
  }
}

export function invalidateConversationsCache(): void {
  clearCompletedUploads()
  conversationsCache.loaded = false
  conversationsCache.rows = null
  conversationsCache.next = undefined
  conversationsCache.error = null
  hydratedConversations = false
  subscribers.forEach((cb) => cb())
}

// A change made to one conversation. It goes into the stored rows, because the list is not
// mounted while a conversation's own page is open, and to the list if it is mounted. The
// loaded older pages stay. null means deleted.
type RowChange = Partial<ConversationRow> | null
const rowChangeSubscribers = new Set<(id: string, change: RowChange) => void>()

export function subscribeConversationRowChange(
  cb: (id: string, change: RowChange) => void
): () => void {
  rowChangeSubscribers.add(cb)
  return () => {
    rowChangeSubscribers.delete(cb)
  }
}

export function notifyConversationRowChange(id: string, change: RowChange): void {
  // A deleted cloud copy no longer proves that the local one can go.
  if (change === null) completedUploads.delete(id)
  const { rows, loaded } = conversationsCache
  if (rows) {
    publishConversationsCache(
      change === null
        ? rows.filter((r) => r.id !== id)
        : rows.map((r) => (r.id === id ? { ...r, ...change } : r))
    )
    conversationsCache.loaded = loaded // a changed row is not a fresh read
  }
  rowChangeSubscribers.forEach((cb) => cb(id, change))
}

// Separate channel for forcing a CLOUD re-fetch (e.g. the continuous-recording
// host after the backend signals `memory_creating`). The local-only
// `subscribeConversations` channel above re-reads local rows; this one tells a
// mounted Conversations list to re-run its full cloud+local fetch.
const cloudRefreshSubscribers = new Set<() => void>()

export function subscribeCloudRefresh(cb: () => void): () => void {
  cloudRefreshSubscribers.add(cb)
  return () => {
    cloudRefreshSubscribers.delete(cb)
  }
}

// Debounced so the host/live-view cleanups (which each call this) coalesce into a
// single cloud re-fetch instead of a burst. `loaded` is cleared immediately so any
// fresh mount still re-fetches; the subscriber notify (which drives in-place
// re-fetch on a mounted list) is the part that's debounced.
let refreshTimer: ReturnType<typeof setTimeout> | null = null

export function refreshCloudConversations(): void {
  conversationsCache.loaded = false
  if (refreshTimer) clearTimeout(refreshTimer)
  refreshTimer = setTimeout(() => {
    refreshTimer = null
    cloudRefreshSubscribers.forEach((cb) => cb())
  }, 400)
}

// Optimistic "pending" conversations: shown in the list the instant a conversation
// is finalized (so it never sits waiting on the slow backend), titled client-side,
// and dropped once the backend's real cloud conversation for that window arrives.
// Pure data ops only — the client-side titling lives in pendingConversations.ts so
// this module stays firebase-free / unit-testable.
let pending: ConversationRow[] = []
// Pending rows are in-memory only; a monotonic suffix keeps same-millisecond ids unique.
let pendingIdSequence = 0

export function getPendingConversations(): ConversationRow[] {
  return pending
}

// Add a placeholder row (empty title → the list renders "loading…" in italic) and
// notify mounted lists. Returns its id so the titler can fill it in.
export function addPendingConversation(transcript: string): string {
  const id = `pending-${Date.now()}-${(pendingIdSequence++).toString(36)}`
  const now = Date.now()
  pending = [
    {
      id,
      title: '',
      emoji: undefined,
      subtitle: new Date(now).toLocaleString(),
      preview: transcript.slice(0, 200) || '(no transcript)',
      source: 'cloud',
      pending: true,
      sortAt: now
    },
    ...pending
  ]
  // Lightweight re-merge (no cloud refetch) — the list folds pendings in alongside
  // its already-loaded rows.
  subscribers.forEach((cb) => cb())
  return id
}

// Drop all optimistic pending rows (sign-out teardown — they belong to the
// outgoing user). Notifies mounted lists so they re-render without the rows.
export function clearPendingConversations(): void {
  conversationsCache.merge = null
  conversationsCache.mergeThrough = undefined
  pending = []
  subscribers.forEach((cb) => cb())
}

export function setPendingTopic(id: string, title: string, emoji: string): void {
  pending = pending.map((p) => (p.id === id ? { ...p, title, emoji: emoji || p.emoji } : p))
  subscribers.forEach((cb) => cb())
}

// Drop pendings the backend has now produced (a cloud conversation within ~2min of
// the pending), plus any past a TTL safety net. Call with the freshly-fetched cloud
// rows during a list load.
export function reconcilePending(cloudRows: ConversationRow[]): void {
  const TTL = 5 * 60_000
  const now = Date.now()
  pending = pending.filter((p) => {
    if (now - p.sortAt > TTL) return false
    const replaced = cloudRows.some(
      (c) => c.sortAt >= p.sortAt - 30_000 && c.sortAt <= p.sortAt + 180_000
    )
    return !replaced
  })
}
