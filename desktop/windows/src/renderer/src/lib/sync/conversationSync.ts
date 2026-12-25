/**
 * Renderer glue between the pure outbox (outbox.ts) and the real world:
 * the Firebase-authed axios client for POST/GET, and the main-process SQLite
 * outbox rows via window.omi.updateLocalConversationSync.
 */
import axios, { type AxiosRequestConfig } from 'axios'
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
  ticket: number | null
): Promise<{ id: string }> {
  let id: string | undefined
  // A retry waits, then signs with the current account: never send to a different one,
  // or once sign-out has paused uploads.
  const config: AxiosRequestConfig & { __canSend: () => Promise<boolean> } = {
    __canSend: async () => (await window.omi.mayUpload(ticket)) && auth.currentUser?.uid === owner
  }
  try {
    const r = await omiApi.post<{ id?: string }>(FROM_SEGMENTS_PATH, req, config)
    id = r.data?.id
  } catch (e) {
    throw classifyPostError(e)
  }
  // A 2xx without an id: the server most likely created something → ambiguous.
  if (!id)
    throw {
      ambiguous: true,
      message: 'from-segments returned no conversation id'
    } satisfies SyncFailure
  return { id }
}

async function listRecentCloud(): Promise<CloudConversationLite[]> {
  const r = await omiApi.get<CloudConversationLite[]>('/v1/conversations', {
    params: { limit: 30, offset: 0 }
  })
  if (!Array.isArray(r.data) || r.data.some((c) => !c || typeof c.id !== 'string' || !c.id)) {
    throw new Error('Invalid recent conversation list')
  }
  return r.data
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

// A server that was down or busy says nothing about the row, so running out of attempts
// against it must not leave a recording on this PC only. Such a row is tried hourly.
// A 500 is left out: it can be about the row itself.
const OUTAGE_RETRY_INTERVAL_MS = 60 * 60_000
const lastOutageRetryAt = new Map<string, number>()

function dueAfterOutage(c: LocalConversation, now: number): boolean {
  if (!/^(compacted: )?HTTP (401|408|429|502|503|504)\b/.test(c.syncError ?? '')) return false
  if (now - (lastOutageRetryAt.get(c.id) ?? 0) < OUTAGE_RETRY_INTERVAL_MS) return false
  lastOutageRetryAt.set(c.id, now)
  return true
}

/** Run the outbox for one row, compacting it when it is over the segment limit. The
 * stored row keeps every original segment. */
async function driveOutbox(
  row: LocalConversation,
  syncState: ConversationSyncState,
  manual: boolean
): Promise<SyncOutcome> {
  const owner = auth.currentUser?.uid
  let ticket: number | null = null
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
      post: (req) => postFromSegments(req, owner, ticket),
      listRecent: listRecentCloud,
      persist: (id, patch) =>
        window.omi.updateLocalConversationSync(
          id,
          compacted && patch.syncError
            ? { ...patch, syncError: COMPACTED_PREFIX + patch.syncError }
            : patch
        ),
      // Reset the attempt cap only when the manual retry wins the database claim.
      claim: async (id) => {
        ticket = await window.omi.beginUpload()
        return ticket !== null && window.omi.claimConversationForPosting(id, manual)
      }
    },
    getPreferences().language
  ).finally(() => (ticket === null ? undefined : window.omi.endUpload()))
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

export function syncLocalConversation(c: LocalConversation): Promise<SyncOutcome | null> {
  return driveConversation(c.id, false)
}

export function resyncConversation(id: string): Promise<SyncOutcome | null> {
  return driveConversation(id, true)
}

// Both entry points must own the row before the first IPC read. Otherwise a
// late manual retry can overwrite an automatic sync that already finished.
async function driveConversation(id: string, manual: boolean): Promise<SyncOutcome | null> {
  if (inFlight.has(id)) return null
  inFlight.add(id)
  try {
    const fresh = await window.omi.getLocalConversation(id)
    if (!fresh || (manual && !fresh.segments?.length)) return null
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
    return await driveOutbox(fresh, state, manual)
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
export async function retryUnsyncedConversations(
  locals: LocalConversation[],
  now = Date.now()
): Promise<boolean> {
  if (now - lastRetryPassAt < RETRY_PASS_MIN_INTERVAL_MS) return false
  lastRetryPassAt = now
  let anyDone = false
  for (const c of locals) {
    if (!isAwaitingSync(c)) continue
    const outOfAttempts = (c.syncAttempts ?? 0) >= MAX_AUTO_SYNC_ATTEMPTS
    const resend = outOfAttempts && refusedForSize(c)
    if (outOfAttempts && !resend && !dueAfterOutage(c, now)) continue
    try {
      const out = await (resend ? resyncConversation(c.id) : syncLocalConversation(c))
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
  lastOutageRetryAt.clear()
}
