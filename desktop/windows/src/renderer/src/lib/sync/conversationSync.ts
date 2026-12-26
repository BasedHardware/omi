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
import { retryAfterMs } from '../retryAfter'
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

/** Give up on frequent AUTOMATIC retries after this many attempts. The user can push the
 * row again with the explicit per-row "Retry sync" action (resyncConversation), which
 * resets the attempt counter. */
export const MAX_AUTO_SYNC_ATTEMPTS = 10
/** A row that gave up without an answer about itself (see mayStillArrive) goes on once a
 * day, up to this many attempts in all. */
export const MAX_SLOW_SYNC_ATTEMPTS = MAX_AUTO_SYNC_ATTEMPTS + 30

const RETRYABLE: ConversationSyncState[] = ['pending', 'posting', 'failed', 'unconfirmed']

// Rows this window is working on.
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

/** One retry pass over the waiting rows. Its requests are sent once each; `outage` is set
 * when an answer (or none) says the server, not the row, is the problem. */
type RetryPass = { outage: { retryAfterMs: number | null } | null }

function noteOutage(pass: RetryPass, e: unknown): void {
  if (!axios.isAxiosError(e)) return
  const status = e.response?.status
  // A 500 is left out: it can be about the row itself.
  if (status === undefined || [401, 408, 429, 502, 503, 504].includes(status))
    pass.outage = { retryAfterMs: retryAfterMs(e.response?.headers) }
}

async function postFromSegments(
  req: FromSegmentsRequest,
  owner: string | undefined,
  ticket: number | null,
  pass?: RetryPass
): Promise<{ id: string }> {
  let id: string | undefined
  // A retry waits, then signs with the current account: never send to a different one,
  // or once sign-out has paused uploads.
  const config: AxiosRequestConfig & {
    __canSend: () => Promise<boolean>
    __maxRetries?: number
  } = {
    ...(pass && { __maxRetries: 0 }),
    __canSend: async () =>
      (await window.omi.mayUpload(ticket)) && auth.currentUser?.uid === owner
  }
  try {
    const r = await omiApi.post<{ id?: string }>(FROM_SEGMENTS_PATH, req, config)
    id = r.data?.id
  } catch (e) {
    if (pass) noteOutage(pass, e)
    throw classifyPostError(e)
  }
  // A 2xx without an id: the server most likely created something → ambiguous.
  if (!id) throw { ambiguous: true, message: 'from-segments returned no conversation id' } satisfies SyncFailure
  return { id }
}

async function listRecentCloud(
  owner: string | undefined,
  pass?: RetryPass
): Promise<CloudConversationLite[]> {
  const config: AxiosRequestConfig & { __canSend: () => boolean; __maxRetries?: number } = {
    __canSend: () => auth.currentUser?.uid === owner,
    params: { limit: 30, offset: 0 },
    ...(pass && { __maxRetries: 0 })
  }
  const r = await omiApi.get<CloudConversationLite[]>('/v1/conversations', config).catch((e) => {
    if (pass) noteOutage(pass, e)
    throw e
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

/** Run the outbox for one row, compacting it when it is over the segment limit. The
 * stored row keeps every original segment. */
async function driveOutbox(
  row: LocalConversation,
  owner: string | undefined,
  syncState: ConversationSyncState,
  manual: boolean,
  pass?: RetryPass
): Promise<SyncOutcome> {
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
      post: (req) => postFromSegments(req, owner, ticket, pass),
      listRecent: () => listRecentCloud(owner, pass),
      persist: (id, patch) =>
        window.omi.updateLocalConversationSync(
          id,
          compacted && patch.syncError
            ? { ...patch, syncError: COMPACTED_PREFIX + patch.syncError }
            : patch
        ),
      // The row can have moved on while the check was out: count only what still waits.
      countFailedCheck: (id) =>
        window.omi.updateLocalConversationSync(id, {
          syncState: 'unconfirmed',
          onlyFrom: 'unconfirmed',
          attempts: manual ? 'restart' : 'add'
        }),
      // Reset the attempt cap only when the manual retry wins the database claim.
      claim: async (id) => {
        ticket = await window.omi.beginUpload()
        return ticket !== null && window.omi.claimConversationForPosting(id, manual)
      }
    },
    getPreferences().language
  ).finally(() => (ticket === null ? undefined : window.omi.endUpload(row.id)))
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
async function driveConversation(
  id: string,
  manual: boolean,
  pass?: RetryPass
): Promise<SyncOutcome | null> {
  if (inFlight.has(id)) return null
  // Asked before the row is read: it is sent for this account and for no later one.
  const owner = auth.currentUser?.uid
  inFlight.add(id)
  try {
    const fresh = await window.omi.getLocalConversation(id)
    if (!fresh || (manual && !fresh.segments?.length)) return null
    const state = fresh.syncState ?? 'local_only'
    // Another window is sending it: reading a row recovers a leftover 'posting'.
    if (state === 'posting') return null
    return await driveOutbox(fresh, owner, state, manual, pass)
  } finally {
    inFlight.delete(id)
  }
}

// Opportunistic retry throttle: at most one pass per minute (a Conversations
// mount triggers it; without the throttle every navigation would re-poke the API).
const RETRY_PASS_MIN_INTERVAL_MS = 60_000
let nextRetryPassAt = 0
let retryPassRunning = false
// When given-up rows may be tried again. Stored, so that a restart does not start over.
const SLOW_RETRY_INTERVAL_MS = 24 * 60 * 60_000
const SLOW_RETRY_AT_KEY = 'omi.syncSlowRetryAt'

function slowRetryIsDue(now: number): boolean {
  const next = Number(localStorage.getItem(SLOW_RETRY_AT_KEY) ?? 0)
  // Further off than one interval: the clock was set back.
  return !(now < next && next - now <= SLOW_RETRY_INTERVAL_MS)
}

/** Whether the last attempt says nothing against the row: its answer was lost, so the server
 * may have it (syncConversation looks there before it sends again), or the server was down. */
function mayStillArrive(c: LocalConversation): boolean {
  return (
    c.syncState === 'unconfirmed' ||
    /^(compacted: )?HTTP (401|408|429|502|503|504)\b/.test(c.syncError ?? '')
  )
}

/** The list's badge. 'failed' offers Retry, so it includes a row with no automatic retry left. */
export function syncBadgeFor(c: LocalConversation): 'pending' | 'failed' | undefined {
  if (c.kind === 'chat') return undefined
  const s = c.syncState
  if (s === 'failed' || (s === 'unconfirmed' && isOutOfRetries(c))) return 'failed'
  if (s === 'pending' || s === 'posting' || s === 'unconfirmed') return 'pending'
  return undefined
}

function isOutOfRetries(c: LocalConversation): boolean {
  return (c.syncAttempts ?? 0) >= MAX_SLOW_SYNC_ATTEMPTS
}

/** Rows that need the cloud list go last, so a failing list cannot hold back the others;
 * then fewest attempts first, so one row that always times out cannot either. */
function byRetryOrder(a: LocalConversation, b: LocalConversation): number {
  const needsList = (c: LocalConversation): number => Number(c.syncState === 'unconfirmed')
  return needsList(a) - needsList(b) || (a.syncAttempts ?? 0) - (b.syncAttempts ?? 0)
}

/**
 * Retry every local row still awaiting sync (serially — the unconfirmed dedupe
 * must see the previous row's outcome in the cloud list), with one attempt per row.
 * The first shared outage ends the pass, and the next one waits as long as the server
 * asked. Returns true when at least one row reached 'done' so the caller can refresh
 * the cloud list.
 */
export async function retryUnsyncedConversations(
  locals: LocalConversation[],
  now = Date.now()
): Promise<boolean> {
  if (retryPassRunning || now < nextRetryPassAt) return false
  retryPassRunning = true
  try {
    return await runRetryPass(locals, now)
  } finally {
    retryPassRunning = false
  }
}

async function runRetryPass(locals: LocalConversation[], now: number): Promise<boolean> {
  nextRetryPassAt = now + RETRY_PASS_MIN_INTERVAL_MS
  const slowRetryDue = slowRetryIsDue(now)
  const startedAt = Date.now()
  const pass: RetryPass = { outage: null }
  let anyDone = false
  const owner = auth.currentUser?.uid
  for (const c of [...locals].sort(byRetryOrder)) {
    if (auth.currentUser?.uid !== owner) break
    if (!isAwaitingSync(c)) continue
    const outOfAttempts = (c.syncAttempts ?? 0) >= MAX_AUTO_SYNC_ATTEMPTS
    const freshAttempts = outOfAttempts && refusedForSize(c)
    if (outOfAttempts && !freshAttempts) {
      if (!slowRetryDue || !mayStillArrive(c) || isOutOfRetries(c)) continue
      localStorage.setItem(SLOW_RETRY_AT_KEY, String(now + SLOW_RETRY_INTERVAL_MS))
    }
    try {
      const out = await driveConversation(c.id, freshAttempts, pass)
      if (out?.status === 'done') anyDone = true
    } catch (e) {
      console.warn('[conv-sync] retry failed for', c.id, e)
    }
    if (pass.outage) {
      const startedAgo = Math.max(0, Date.now() - startedAt)
      nextRetryPassAt = Math.max(nextRetryPassAt, now + startedAgo + (pass.outage.retryAfterMs ?? 0))
      break
    }
  }
  return anyDone
}

/** Test hook: forget what a restart forgets (module state persists across tests). */
export function __resetRetryThrottle(): void {
  nextRetryPassAt = 0
  retryPassRunning = false
}
