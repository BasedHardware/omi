/**
 * Renderer glue between the pure outbox (outbox.ts) and the real world:
 * the Firebase-authed axios client for POST/GET, and the main-process SQLite
 * outbox rows via window.omi.updateLocalConversationSync.
 */
import axios from 'axios'
import { omiApi } from '../apiClient'
import { auth } from '../firebase'
import { getPreferences } from '../preferences'
import { recordingRecoveryEnabled, trackRecordingRecovery } from '../recordingRecovery'
import {
  FROM_SEGMENTS_PATH,
  MAX_UPLOAD_SEGMENTS,
  compactSegments,
  syncConversation,
  type CloudConversationLite,
  type FromSegmentsRequest,
  type SyncFailure,
  type SyncOutcome
} from './outbox'
import type { ConversationSyncState, LocalConversation } from '../../../../shared/types'

/** Give up on AUTOMATIC retries after this many attempts. The row stays visible
 * as 'Sync failed'; the user can push it again with the explicit per-row "Retry
 * sync" action (resyncConversation), which resets the attempt counter. */
export const MAX_AUTO_SYNC_ATTEMPTS = 10

const RETRYABLE: ConversationSyncState[] = ['pending', 'posting', 'failed', 'unconfirmed']

// POSTs in flight in THIS process — the one case where a 'posting' row is not a
// crash leftover. Everything found 'posting' outside this set is recovered as
// 'unconfirmed' (the app died mid-POST: ambiguous by definition).
const inFlight = new Set<string>()

// Aborts this window's uploads when sign-out is about to delete their recordings.
let uploads = new AbortController()

/** Stop every upload in flight here, including one waiting to retry. */
export function cancelUploads(): void {
  uploads.abort()
  uploads = new AbortController()
}

/** Classify an axios failure for the outbox: an HTTP error RESPONSE proves the
 * server did not create the conversation (→ definite, safe to re-post); no
 * response (timeout / connection drop) is ambiguous. */
function classifyPostError(e: unknown): SyncFailure {
  if (axios.isAxiosError(e)) {
    if (e.response) {
      const detail = typeof e.response.data?.detail === 'string' ? ` ${e.response.data.detail}` : ''
      return { ambiguous: false, message: `HTTP ${e.response.status}${detail}`.slice(0, 300) }
    }
    return { ambiguous: true, message: e.message || 'network error' }
  }
  return { ambiguous: true, message: e instanceof Error ? e.message : String(e) }
}

async function postFromSegments(
  req: FromSegmentsRequest,
  owner: string | undefined,
  signal: AbortSignal
): Promise<{ id: string }> {
  let id: string | undefined
  // A retry waits, then signs with the current account: never send to a different one.
  const config = { signal, __canSend: () => auth.currentUser?.uid === owner }
  try {
    const r = await omiApi.post<{ id?: string }>(FROM_SEGMENTS_PATH, req, config)
    id = r.data?.id
  } catch (e) {
    throw classifyPostError(e)
  }
  // A 2xx without an id: the server most likely created something → ambiguous.
  if (!id) throw { ambiguous: true, message: 'from-segments returned no conversation id' } satisfies SyncFailure
  return { id }
}

async function listRecentCloud(): Promise<CloudConversationLite[]> {
  const r = await omiApi.get<CloudConversationLite[]>('/v1/conversations', {
    params: { limit: 30, offset: 0 }
  })
  return Array.isArray(r.data) ? r.data : []
}

/** True when this local row belongs to (or could enter) the sync pipeline. */
export function isAwaitingSync(c: LocalConversation): boolean {
  return RETRYABLE.includes(c.syncState ?? 'local_only') && (c.segments?.length ?? 0) > 0
}

// Marks an error from a compacted upload, so a row is given fresh attempts for its
// size only once.
const COMPACTED_PREFIX = 'compacted: '

/** A row the server refused while it was over the segment limit, before this client
 * compacted uploads. Sending it again now can succeed. */
function refusedForSize(c: LocalConversation): boolean {
  return (
    recordingRecoveryEnabled() &&
    c.syncState === 'failed' &&
    (c.segments?.length ?? 0) > MAX_UPLOAD_SEGMENTS &&
    /^HTTP (413|422)\b/.test(c.syncError ?? '')
  )
}

/** Run the outbox for one row, compacting it when it is over the segment limit. The
 * stored row keeps every original segment. */
async function driveOutbox(
  row: LocalConversation,
  syncState: ConversationSyncState,
  resetAttempts = false
): Promise<SyncOutcome> {
  const owner = auth.currentUser?.uid
  const { signal } = uploads
  const original = row.segments ?? []
  const segments = recordingRecoveryEnabled() ? compactSegments(original) : original
  const compacted = segments !== original
  const out = await syncConversation(
    {
      id: row.id,
      startedAt: row.startedAt,
      endedAt: row.endedAt,
      segments,
      syncState,
      cloudId: row.cloudId
    },
    {
      post: (req) => postFromSegments(req, owner, signal),
      listRecent: listRecentCloud,
      persist: (id, patch) =>
        window.omi.updateLocalConversationSync(
          id,
          compacted && patch.syncError
            ? { ...patch, syncError: COMPACTED_PREFIX + patch.syncError }
            : patch
        ),
      claim: (id) =>
        resetAttempts
          ? window.omi.claimConversationForPosting(id, true)
          : window.omi.claimConversationForPosting(id)
    },
    getPreferences().language
  )
  if (compacted && out.status !== 'skipped') {
    trackRecordingRecovery(
      {
        component: 'sync_dispatch',
        from: 'full_segments',
        to: 'compacted_segments',
        reason: 'segment_limit',
        outcome: out.status === 'done' ? 'recovered' : 'degraded'
      },
      { segments: original.length }
    )
  }
  return out
}

/**
 * Drive one local conversation through the outbox against the real backend.
 * Returns null when it's already being synced by THIS process (inFlight guard).
 *
 * The passed `c` may be a STALE snapshot (e.g. read by a list load that raced an
 * earlier sync of the same row), so we re-read the row's current state from the
 * DB before deciding, and the pending→posting flip is a DB-level compare-and-swap
 * (claimConversationForPosting). Together these ensure exactly one POST even when
 * two drivers (stop's fire-and-forget + the list retry pass) target one row.
 */
export async function syncLocalConversation(c: LocalConversation): Promise<SyncOutcome | null> {
  if (inFlight.has(c.id)) return null
  inFlight.add(c.id)
  try {
    // Re-read fresh — never act on the caller's possibly-stale syncState/segments.
    const fresh = (await window.omi.getLocalConversation(c.id)) ?? c
    let state = fresh.syncState ?? 'local_only'
    if (state === 'posting') {
      // A 'posting' row with no in-process owner is a crash mid-POST (ambiguous):
      // recover to 'unconfirmed' so the dedupe check runs before any re-post.
      await window.omi.updateLocalConversationSync(fresh.id, {
        syncState: 'unconfirmed',
        syncError: 'recovered: app closed during a previous post'
      })
      state = 'unconfirmed'
    }
    return await driveOutbox(fresh, state)
  } finally {
    inFlight.delete(c.id)
  }
}

/**
 * Manual per-row re-sync for a wedged row (auto-retries exhausted, or the user
 * wants to force it): reset the attempt counter and drive it once more. Returns
 * the outcome, or null if the row can't be re-synced (already syncing / gone /
 * no segments).
 */
export async function resyncConversation(id: string): Promise<SyncOutcome | null> {
  if (inFlight.has(id)) return null
  const row = await window.omi.getLocalConversation(id)
  if (!row || (row.segments?.length ?? 0) === 0) return null
  // Reset attempts so the auto-retry cap no longer skips it; keep the current
  // state (failed/unconfirmed) so the outbox still runs the dedupe path.
  await window.omi.updateLocalConversationSync(id, {
    syncState: row.syncState === 'done' ? 'done' : (row.syncState ?? 'pending')
  })
  inFlight.add(id)
  try {
    const state = row.syncState === 'posting' ? 'unconfirmed' : (row.syncState ?? 'pending')
    return await driveOutbox(row, state, true)
  } finally {
    inFlight.delete(id)
  }
}

// Opportunistic retry throttle: at most one pass per minute (a Conversations
// mount triggers it; without the throttle every navigation would re-poke the API).
const RETRY_PASS_MIN_INTERVAL_MS = 60_000
let lastRetryPassAt = 0

/**
 * Retry every local row still awaiting sync (serially — the unconfirmed dedupe
 * must see the previous row's outcome in the cloud list). Returns true when at
 * least one row reached 'done' so the caller can refresh the cloud list.
 */
export async function retryUnsyncedConversations(locals: LocalConversation[], now = Date.now()): Promise<boolean> {
  if (now - lastRetryPassAt < RETRY_PASS_MIN_INTERVAL_MS) return false
  lastRetryPassAt = now
  let anyDone = false
  for (const c of locals) {
    if (!isAwaitingSync(c)) continue
    const outOfAttempts = (c.syncAttempts ?? 0) >= MAX_AUTO_SYNC_ATTEMPTS
    if (outOfAttempts && !refusedForSize(c)) continue
    try {
      const out = await (outOfAttempts ? resyncConversation(c.id) : syncLocalConversation(c))
      if (out?.status === 'done') anyDone = true
    } catch (e) {
      console.warn('[conv-sync] retry failed for', c.id, e)
    }
  }
  return anyDone
}

/** Test hook: reset the throttle (module state persists across tests). */
export function __resetRetryThrottle(): void {
  lastRetryPassAt = 0
}
