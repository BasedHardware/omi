/**
 * Client-owned outbox for syncing screen-session conversations to Omi via
 * POST /v1/conversations/from-segments.
 *
 * The server keys from-segments requests by client_session_id. Older rows can
 * lack that key, so ambiguous uploads still require reconciliation before retry.
 *
 *   1. An outbox row is persisted BEFORE the first POST (state 'pending').
 *   2. 'posting' marks an in-flight POST; it resolves to exactly one of:
 *        - 'done'        HTTP success → cloud id recorded.
 *        - 'failed'      an HTTP error RESPONSE arrived → the server did not
 *                        create a conversation → safe to re-post later.
 *        - 'unconfirmed' AMBIGUOUS: timeout / connection drop after send — the
 *                        server may or may not have created the conversation.
 *   3. A retry from 'unconfirmed' NEVER re-posts blindly. It first fetches the
 *      recent cloud conversations and checks for our session or a legacy
 *      timestamp match. If neither is present, re-post with the same key.
 *   4. A row found in 'posting' with no in-flight request in this process is a
 *      crash mid-POST — recover it as 'unconfirmed' (ambiguous by definition).
 *
 * Rate limit: from-segments allows 30/hour. One-off retries ride the normal
 * axios 429 backoff; bulk backfill is paced separately (see backfill.ts).
 */
import type {
  ConversationSyncPatch,
  ConversationSyncState,
  LocalConversation,
  SyncSegment
} from '../../../../shared/types'

export const FROM_SEGMENTS_PATH = '/v1/conversations/from-segments'

/** The server refuses a request with more segments than this
 * (CreateConversationFromTranscriptRequest.transcript_segments). */
export const MAX_UPLOAD_SEGMENTS = 500

/** Merge neighbouring segments until the recording fits one request, keeping all
 * text in order. Port of macOS LegacySegmentCompaction.swift: a group with more
 * than one speaker is labelled MIXED. Returns the input itself when it fits. */
export function compactSegments(
  segments: SyncSegment[],
  maxSegments = MAX_UPLOAD_SEGMENTS
): SyncSegment[] {
  if (segments.length <= maxSegments) return segments
  return Array.from({ length: maxSegments }, (_, i) => {
    const group = segments.slice(
      Math.floor((i * segments.length) / maxSegments),
      Math.floor(((i + 1) * segments.length) / maxSegments)
    )
    const first = group[0]
    const sameSpeaker = group.every(
      (s) =>
        s.speaker === first.speaker &&
        s.speaker_id === first.speaker_id &&
        s.is_user === first.is_user &&
        s.person_id === first.person_id
    )
    return {
      text: group.map((s) => s.text).join(' '),
      speaker: sameSpeaker ? first.speaker : 'MIXED',
      speaker_id: sameSpeaker ? first.speaker_id : null,
      is_user: sameSpeaker && first.is_user,
      person_id: sameSpeaker ? first.person_id : null,
      start: first.start,
      // Two merged lanes can overlap, so the last segment may not end last.
      end: Math.max(...group.map((s) => s.end))
    }
  })
}

/**
 * The single place that decides whether a local row enters the sync pipeline:
 * with segments it's queued ('pending' — persisted BEFORE any POST); without,
 * there is nothing to sync and it stays a plain local row ('local_only').
 * Both producers (useRecorder's session stop and backfill's transcript
 * synthesis) go through here so the eligibility judgment can't fork.
 */
export function queueForSync(base: LocalConversation, segments: SyncSegment[]): LocalConversation {
  return {
    ...base,
    segments,
    syncState: segments.length > 0 ? 'pending' : 'local_only'
  }
}

/** Legal outbox transitions (see the state chart on ConversationSyncState). */
const TRANSITIONS: Record<ConversationSyncState, ConversationSyncState[]> = {
  local_only: ['pending'],
  pending: ['posting'],
  posting: ['done', 'failed', 'unconfirmed'],
  failed: ['posting'],
  unconfirmed: ['posting', 'done'],
  done: []
}

export function canTransition(from: ConversationSyncState, to: ConversationSyncState): boolean {
  return TRANSITIONS[from]?.includes(to) ?? false
}

export type SyncableConversation = {
  id: string
  startedAt: number // epoch ms
  endedAt: number // epoch ms
  segments: SyncSegment[]
  syncState: ConversationSyncState
  cloudId?: string | null
}

export type FromSegmentsRequest = {
  transcript_segments: SyncSegment[]
  started_at: string
  finished_at: string
  language: string
  source: 'desktop'
  client_platform: 'windows'
  client_session_id: string
}

// Keep the same local session ID across retries.
export function buildFromSegmentsRequest(conv: SyncableConversation, language = 'en'): FromSegmentsRequest {
  return {
    transcript_segments: conv.segments,
    started_at: new Date(conv.startedAt).toISOString(),
    finished_at: new Date(conv.endedAt).toISOString(),
    language,
    source: 'desktop',
    client_platform: 'windows',
    client_session_id: conv.id
  }
}

/** The slice of a cloud conversation the dedupe check needs. */
export type CloudConversationLite = {
  id: string
  source?: string | null
  external_data?: { from_segments_client_session_id?: string | null } | null
  started_at?: string | null
  finished_at?: string | null
  transcript_segments?: unknown[] | null
}

const MATCH_TOLERANCE_MS = 2_000

const spokenText = (segments: readonly unknown[] | null | undefined): string =>
  (segments ?? [])
    .map((s) => (s as { text?: unknown } | null)?.text)
    .filter((t) => typeof t === 'string')
    .join(' ')
    .replace(/\s+/g, ' ')
    .trim()

// Only ambiguous uploads can use legacy rows without a session key, and only with the same
// text: a match marks the local recording as uploaded, so sign-out deletes it without
// asking. Without a match it is sent again under its own session key, which the server
// stores once. Never let a timestamp match override a different session or source.
export function findCloudMatch(
  conv: Pick<SyncableConversation, 'id' | 'startedAt' | 'endedAt' | 'syncState'> & {
    segments?: readonly unknown[]
  },
  cloud: CloudConversationLite[],
  toleranceMs = MATCH_TOLERANCE_MS
): string | null {
  type Candidate = { id: string; startDiff: number }
  const text = spokenText(conv.segments)
  const candidates: Candidate[] = []
  for (const c of cloud) {
    if (!c.id || (c.source != null && c.source !== 'desktop')) continue
    const session = c.external_data?.from_segments_client_session_id
    if (session != null) {
      if (session === conv.id) return c.id
      continue
    }
    if (conv.syncState !== 'unconfirmed' || !c.started_at || !c.finished_at) continue
    const started = Date.parse(c.started_at)
    const finished = Date.parse(c.finished_at)
    const startDiff = Math.abs(started - conv.startedAt)
    const endDiff = Math.abs(finished - conv.endedAt)
    if (!(startDiff <= toleranceMs && endDiff <= toleranceMs)) continue
    if (!text || spokenText(c.transcript_segments) !== text) continue
    candidates.push({ id: c.id, startDiff })
  }
  candidates.sort((a, b) => a.startDiff - b.startDiff)
  return candidates[0]?.id ?? null
}

/** A classified POST failure. `ambiguous: false` requires positive evidence that
 * the server did NOT create the conversation (an HTTP error response). */
export type SyncFailure = { ambiguous: boolean; message: string }

function normalizeFailure(e: unknown): SyncFailure {
  const anyE = e as { ambiguous?: unknown; message?: unknown }
  return {
    // Unclassified throws default to AMBIGUOUS: never blind-repost on a maybe.
    ambiguous: typeof anyE?.ambiguous === 'boolean' ? anyE.ambiguous : true,
    message: typeof anyE?.message === 'string' && anyE.message ? anyE.message : String(e)
  }
}

export type SyncDeps = {
  /** POST from-segments; resolve with the created conversation id. Rejections
   * should carry `{ ambiguous, message }` (see classify helpers in
   * conversationSync.ts); unclassified rejections are treated as ambiguous. */
  post: (req: FromSegmentsRequest) => Promise<{ id: string }>
  /** Recent cloud conversations, newest first (for the unconfirmed dedupe). */
  listRecent: () => Promise<CloudConversationLite[]>
  /** Count a cloud check that failed as one attempt. */
  countFailedCheck: (id: string) => Promise<void>
  /** Persist an outbox transition (IPC → SQLite in production). */
  persist: (id: string, patch: ConversationSyncPatch) => Promise<void>
  /** Atomically flip pending/failed/unconfirmed → posting; resolve true iff THIS
   * call won. The compare-and-swap that gates the one POST: a stale-snapshot
   * second driver loses the claim and backs off instead of duplicating. */
  claim: (id: string) => Promise<boolean>
}

export type SyncOutcome =
  | { status: 'done'; cloudId: string; deduped: boolean }
  | { status: 'failed'; error: string }
  | { status: 'unconfirmed'; error: string }
  // Another driver won the CAS claim (or the row moved on) — this call did
  // nothing and must not POST. Not an error.
  | { status: 'skipped' }

/**
 * Drive one conversation through the outbox to a terminal-ish state. Accepts
 * rows in any non-'posting' state ('local_only' rows — backfill — pass through
 * 'pending' first; recover crashed 'posting' rows to 'unconfirmed' before
 * calling, see recoverInterruptedPostOn in main/ipc/conversationOutbox.ts).
 */
export async function syncConversation(
  conv: SyncableConversation,
  deps: SyncDeps,
  language = 'en'
): Promise<SyncOutcome> {
  let state = conv.syncState

  if (state === 'done') return { status: 'done', cloudId: conv.cloudId ?? '', deduped: false }
  if (state === 'posting') throw new Error(`syncConversation(${conv.id}): already posting`)

  if (state === 'local_only') {
    await deps.persist(conv.id, { syncState: 'pending' })
    state = 'pending'
  }

  if (conv.segments.length === 0) {
    await deps.persist(conv.id, { syncState: 'failed', syncError: 'no segments to sync' })
    return { status: 'failed', error: 'no segments to sync' }
  }

  // Unconfirmed → the mandatory dedupe check BEFORE any re-post.
  if (state === 'unconfirmed') {
    let cloud: CloudConversationLite[]
    try {
      cloud = await deps.listRecent()
    } catch (e) {
      // Can't verify → stay unconfirmed; a later retry re-runs the check, up to the limit.
      await deps.countFailedCheck(conv.id)
      return { status: 'unconfirmed', error: `dedupe check failed: ${(e as Error).message}` }
    }
    const match = findCloudMatch({ ...conv, syncState: state }, cloud)
    if (match) {
      await deps.persist(conv.id, { syncState: 'done', cloudId: match, syncError: null })
      return { status: 'done', cloudId: match, deduped: true }
    }
    // No visible match. Retry with the original session key.
  }

  // CAS: only one driver may flip this row to 'posting'. A stale-snapshot
  // second driver (or one racing the same row) loses here and backs off.
  if (!(await deps.claim(conv.id))) return { status: 'skipped' }
  try {
    const { id: cloudId } = await deps.post(buildFromSegmentsRequest(conv, language))
    await deps.persist(conv.id, { syncState: 'done', cloudId, syncError: null })
    return { status: 'done', cloudId, deduped: false }
  } catch (e) {
    const failure = normalizeFailure(e)
    const to: ConversationSyncState = failure.ambiguous ? 'unconfirmed' : 'failed'
    await deps.persist(conv.id, { syncState: to, syncError: failure.message })
    return failure.ambiguous
      ? { status: 'unconfirmed', error: failure.message }
      : { status: 'failed', error: failure.message }
  }
}
