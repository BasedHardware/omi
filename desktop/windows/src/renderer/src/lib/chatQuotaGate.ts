import type { ChatUsageQuota } from './omiApi.generated'
import { chatPauseText, fetchChatQuota, TOP_PLAN_ID } from './billing'
import { auth } from './firebase'
import type { ChatPauseText } from '../../../shared/types'

// The bar's pre-send chat-quota gate — a port of macOS FloatingBarUsageLimiter
// (Desktop/Sources/FloatingControlBar/FloatingBarUsageLimiter.swift). The bar
// could previously talk past the user's monthly limit: the main window probes
// the quota after a send (UsageLimitTriggerHost), but the bar's send path had no
// gate at all, so a free user over their limit could keep asking from the bar.
//
// Contract (backend /v1/users/me/usage-quota, ChatUsageQuota):
//  - `allowed: false` is the server's verdict — always blocked.
//  - `allowed: true` + a `questions` limit — Mac ALSO blocks locally once
//    used + optimisticDelta >= limit, so back-to-back sends between two server
//    syncs can't slip past the cap. There is no local estimate for `cost_usd`
//    (Architect/Pro) plans, so those trust the server snapshot alone.
//  - No BYOK branch: the backend returns allowed=true / limit=null for BYOK
//    users before anything else (users.py), so trusting `allowed` is enough
//    (Mac's client-side APIKeyService check is a fast path Windows has no UI for).
//
// FAIL-OPEN by design: no snapshot (cold start, network blip, fetch error) =>
// not limited. Mac does the same (`guard let quota = serverQuota else { return
// false }` — "allow the query, the server will enforce"), and the server is the
// real enforcer either way. A network blip must never lock a paying user out of
// their assistant.
//
// Hot path stays network-free: the snapshot is cached and refreshed on mount +
// on every bar reveal. A send only awaits the network in the cold-start case
// where no snapshot exists yet (Mac's lazy pre-query sync,
// FloatingControlBarWindow.swift:4239-4256), and concurrent syncs are deduped.
// That ONE await is time-boxed: apiClient retries 429/503 with backoff (5 tries,
// up to 16s apart), so an unbounded await would let a flaky backend stall a send
// — and a voice turn — for ~30s with no feedback. On timeout we fail open (the
// server still enforces) and the sync lands in the background for the next send.

/** Longest a cold-start send may wait on the first quota sync before failing open. */
export const COLD_START_SYNC_TIMEOUT_MS = 5_000

/** Floor between two network refreshes of the same snapshot.
 *
 *  `sync()` is called on every floating-bar reveal (BarApp's onShow) and after every
 *  completed chat reply (UsageLimitTriggerHost) — both driven by the primary voice
 *  interaction, so they fire many times a minute in ordinary use. Its only guard was
 *  an in-flight dedupe, which does nothing for calls that are merely sequential, so
 *  N taps meant N `GET /v1/users/me/usage-quota`.
 *
 *  A month-to-date counter does not move meaningfully inside a minute, and the gate
 *  already tracks sends between refreshes with `recordQuery()`'s optimistic delta, so
 *  the verdict stays correct across the gap. A cold start (no snapshot at all) is
 *  never throttled — that path is load-bearing for blocking an over-cap user. */
export const MIN_SYNC_INTERVAL_MS = 60_000

/** Resolve when `p` settles or the bound elapses, whichever comes first. */
function withTimeout(p: Promise<void>, ms: number): Promise<void> {
  return new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms)
    void p.finally(() => {
      clearTimeout(timer)
      resolve()
    })
  })
}

export type ChatQuotaGate = {
  /** Refresh the snapshot from the server (resets the optimistic delta). Never
   *  throws — a failed sync leaves the previous snapshot in place. */
  sync: () => Promise<void>
  /** Pre-send verdict. Awaits ONE quota fetch only when no snapshot exists yet. */
  check: () => Promise<QuotaVerdict>
  /** Synchronous verdict from the local snapshot ONLY — never the network. Used by
   *  the PTT pre-capture veto, where a key press must not wait on any await. No
   *  snapshot yet ⇒ { blocked:false } (fail open, same posture as check()'s
   *  cold-start branch, minus the one sync it deliberately cannot afford here). */
  checkSync: () => QuotaVerdict
  /** Verdict from a fresh read, for a send the server refused after check() let it go. Only the top
   *  plan reads something else than usual then, so on a known other plan nothing is fetched. */
  recheck: () => Promise<QuotaVerdict>
  /** Count a query sent since the last server sync (call after a send goes out). */
  recordQuery: () => void
  /** Test/seam: apply a snapshot directly. */
  applyQuota: (quota: ChatUsageQuota) => void
  isLimitReached: () => boolean
}

export type QuotaVerdict =
  | { blocked: false }
  | { blocked: true; message: string; pause?: ChatPauseText }

/** Mac's FloatingBarUsageLimiter.limitDescription. */
export function limitDescription(quota: ChatUsageQuota | null): string {
  const limit = quota?.limit
  if (!quota || limit == null) return 'your monthly free message limit'
  if (quota.unit === 'cost_usd') {
    return `your $${limit.toFixed(0)} ${quota.plan} monthly spend limit`
  }
  return `${Math.round(limit)} ${quota.plan} messages this month`
}

/** The blocked-send copy, verbatim from Mac's floating bar (typed bubble AND the
 *  spoken line — FloatingControlBarWindow.swift:4262 / :4453). */
export function limitMessage(quota: ChatUsageQuota | null): string {
  const pause = chatPauseText(quota)
  if (pause) return `${pause.title}. ${pause.detail}`
  return `You've reached ${limitDescription(quota)}. Upgrade to keep chatting without restrictions.`
}

/** Mac's FloatingBarUsageLimiter.isLimitReached, minus the BYOK fast path (see
 *  the header: the backend already exempts BYOK server-side). */
export function isLimitReached(quota: ChatUsageQuota | null, optimisticDelta: number): boolean {
  if (!quota) return false
  // A snapshot from before the reset says nothing about the time after it.
  if (quota.reset_at != null && quota.reset_at * 1000 <= Date.now()) return false
  if (quota.allowed === false) return true
  if (quota.unit !== 'questions' || quota.limit == null) return false
  return (quota.used ?? 0) + optimisticDelta >= quota.limit
}

export function createChatQuotaGate(
  fetchQuota: () => Promise<ChatUsageQuota> = fetchChatQuota,
  coldStartTimeoutMs: number = COLD_START_SYNC_TIMEOUT_MS,
  minSyncIntervalMs: number = MIN_SYNC_INTERVAL_MS,
  currentUid: () => string | undefined = () => auth.currentUser?.uid
): ChatQuotaGate {
  // The account everything below belongs to.
  let owner = currentUid()
  let quota: ChatUsageQuota | null = null
  let optimisticDelta = 0
  // Dedupe concurrent syncs (a reveal-refresh racing a cold-start send fetch).
  let inFlight: Promise<void> | null = null
  // When the last refresh was ATTEMPTED (0 = never). Attempt, not success, so a
  // failing backend backs off too instead of being re-probed on every reveal.
  let lastSyncAt = 0

  /** One account's limit says nothing about the next one signed in on this PC. */
  const forgetPreviousAccount = (): void => {
    const uid = currentUid()
    if (uid === owner) return
    owner = uid
    quota = null
    optimisticDelta = 0
    lastSyncAt = 0
    inFlight = null
  }

  const applyQuota = (next: ChatUsageQuota): void => {
    forgetPreviousAccount()
    quota = next
    optimisticDelta = 0
    // A snapshot handed in from elsewhere (e.g. a send response) is just as fresh as
    // one we fetched, so it restarts the interval rather than being ignored by it.
    lastSyncAt = Date.now()
  }

  const sync = (): Promise<void> => {
    forgetPreviousAccount()
    if (inFlight) return inFlight
    // One probe per interval, counted from the last ATTEMPT. The first probe of a
    // session is never throttled (lastSyncAt is 0), so check()'s cold start still gets
    // the fetch it needs to keep an already-over-cap user from getting a free send.
    //
    // Failures are throttled too, deliberately. `fetchChatQuota` goes through
    // apiClient, which already retries 429/503 five times with capped backoff, so a
    // rejection here means the endpoint is genuinely down — and re-probing it on every
    // bar reveal is the same waste this floor exists to remove. The gate is fail-open
    // on a missing snapshot by design, so the cost of waiting is bounded and known.
    if (Date.now() - lastSyncAt < minSyncIntervalMs) return Promise.resolve()
    lastSyncAt = Date.now()
    const reader = owner
    const read = fetchQuota()
      .then((next) => {
        // Not for the account that has left, and not over a newer read.
        if (inFlight === read && currentUid() === reader) applyQuota(next)
      })
      .catch(() => {
        // Silent + fail-open: a quota probe must never surface an error or block
        // the user (same posture as maybeTriggerChatQuotaPopup in usageLimit.ts).
      })
      .finally(() => {
        if (inFlight === read) inFlight = null
      })
    inFlight = read
    return read
  }

  const verdict = (): QuotaVerdict => {
    forgetPreviousAccount()
    if (!isLimitReached(quota, optimisticDelta)) return { blocked: false }
    return { blocked: true, message: limitMessage(quota), pause: chatPauseText(quota) }
  }

  return {
    sync,
    applyQuota,
    isLimitReached: () => verdict().blocked,
    recordQuery: () => {
      forgetPreviousAccount()
      optimisticDelta += 1
    },
    recheck: async () => {
      forgetPreviousAccount()
      if (!quota || quota.plan_type === TOP_PLAN_ID) {
        // A read already on its way may have left before the refusal.
        inFlight = null
        lastSyncAt = 0
        await withTimeout(sync(), coldStartTimeoutMs)
      }
      return verdict()
    },
    check: async () => {
      forgetPreviousAccount()
      // Cold start: force one sync so a user already over the cap can't get a free
      // send in before the first snapshot lands. A snapshot that refuses is read
      // again too, because nothing else refreshes it once sends stop: a person who
      // upgraded stayed blocked until a restart. Sends within the limit never hit
      // the network here. Time-boxed — a stalled probe never holds the send (see
      // withTimeout above).
      if (!quota || isLimitReached(quota, optimisticDelta)) {
        await withTimeout(sync(), coldStartTimeoutMs)
      }
      return verdict()
    },
    checkSync: () => {
      // Same verdict as check(), minus the cold-start sync — a PTT gesture cannot
      // block on the network. No snapshot ⇒ isLimitReached is false ⇒ fail open.
      return verdict()
    }
  }
}
