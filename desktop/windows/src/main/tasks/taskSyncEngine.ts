// Track 3 — the local-first task SYNC ENGINE (main process). A faithful port of
// macOS `TasksStore`: the single source of truth for the user-facing Tasks list.
// It OWNS the local SQLite action_items store (via the ipc/db wrappers) AND
// hand-rolls the backend REST (`net.fetch` + the relayed session), exactly like
// aiUserProfile/service.ts and the focus/persist dual-write. The renderer is thin
// — it drives everything through the `tasks:*` IPC channels (see ipc/tasks.ts);
// it never calls the backend for tasks directly.
//
// TOKEN MODEL (Windows): the Firebase token lives in the RENDERER, so the engine
// reads the SHARED backend session held by assistants/core/session.ts (relayed by
// the renderer on sign-in + hourly refresh). With no session, every REST path is a
// soft no-op and reads/writes stay purely local until a session arrives.
//
// SAFETY — the epoch guard (core/session.ts): a write that follows an `await` must
// re-check `getSessionEpoch()` against the epoch pinned before the request. A
// sign-out (or user switch) mid-request bumps the epoch, so the result is dropped
// rather than written into the next user's DB. Every request also composes the
// session's `getAbortSignal()` so it dies promptly on a session change.
//
// OPTIMISTIC WRITE-THROUGH (Mac behavior, ported verbatim):
//   - create : insert local (unsynced) → POST → markSynced on success; on failure
//              stays unsynced (retried at next sync). NEVER reverted.
//   - toggle : flip local → PATCH; on success absorb the server echo; on failure
//              REVERT the local completion.
//   - update : edit local → PATCH; on failure keep-local and send again at the next
//              sync, unless another device changed the field since (its value wins).
//   - delete : HARD-delete local and cancel its waiting edits → DELETE; on failure
//              keep-local-deleted.
//
// SYNC MODEL (the Firestore-read fix): local reads NEVER trigger a backend
// listing. A single throttled background sync (≤1 per 5 min + in-flight dedup)
// reconciles via the cheap ID census (`GET /v1/action-items/ids?completed=`),
// fetching per-id documents only for ids that are new or moved buckets — a
// steady state with no remote changes costs two census requests and ZERO
// document transfers. Full paged listings are reserved for the one-time
// per-account populate (versioned flag) and the explicit user reconcile
// the every-read `?limit=500` listing storm is gone. Remaining full listings
// (populate / explicit reconcile) page at 100, not 500.
//
// FIX (ii) — embedding eviction via DEPENDENCY INJECTION (no hard import of the
// embedding service): `setTaskDeletionListener` wires a callback that every
// hard-delete path (deleteTask + removeMissingTasks) calls with the storage-
// returned deleted ids. App startup wires the embedding index's evictor to it.
import { createHash, randomUUID } from 'node:crypto'
import { BrowserWindow, net } from 'electron'
import {
  answerEdit,
  deleteActionItemByBackendId,
  dropPendingEdit,
  getAppMeta,
  getFilteredActionItems,
  getLocalActionItems,
  getPendingEdits,
  getSyncedActionItemIds,
  getUnsyncedActionItems,
  insertLocalActionItem,
  markEditSent,
  markSyncedActionItem,
  savePendingEdits,
  setAppMeta,
  syncTaskActionItems,
  updateActionItemFields,
  updateCompletionStatus
} from '../ipc/db'
import {
  fetchWithFreshToken,
  getAbortSignal,
  getBackendSession,
  getSessionEpoch,
  type BackendSession
} from '../assistants/core/session'
import type { PendingEdit, TaskEdit } from '../ipc/taskStore'
import type {
  ActionItemRecord,
  SyncActionItem,
  TaskCreateFields,
  TaskDashboardSlices,
  TaskOpFailure,
  TaskUpdateFields
} from '../../shared/types'
// Event-driven promotion (Mac's TasksStore complete/delete triggers). Import is
// cycle-safe: create.ts imports only ipc/db, taskEmbeddingService, core/session,
// electron, and shared types — none of which import this engine.
import { promoteIfNeeded } from '../assistants/tasks/create'
// The 429-storm signal (backendDegraded.ts imports only electron/tracker/fallback —
// never this engine). No missing task is checked or deleted during a storm.
import { isBackendDegraded } from '../observability/backendDegraded'
import { recordFallback } from '../observability/fallback'

const REQUEST_TIMEOUT_MS = 15_000
// Background sync cadence: ONE census-based reconcile per 5 minutes max, however
// many local reads / focus events ask for one. This single number is what kills
// the every-read listing storm (billing RCA 2026-08: ~61-73 RPS of
// `GET /v1/action-items?limit=500` from omi-windows). Mac's TasksStore uses the
// same 5-minute reconcile bound. Populate/reconcile listings now page at 100.
const SYNC_THROTTLE_MS = 5 * 60_000
// A FAILED background sync retries at most this often (not the full 5-min window)
// so an offline-then-online user isn't locked out of freshness, while a 429 storm
// still only sees ≤2 sync attempts per minute instead of the old per-read storm.
const SYNC_RETRY_MS = 30_000
// Page size for full listings. Match macOS TasksStore (pageSize = 100). The
// backend accepts up to 500, but a 500-doc full-document page on a heavy
// account exceeds the Windows 15s client timeout and the backend 30s GET timeout.
const PAGE_LIMIT = 100
// Hard ceiling on paging so a runaway `has_more` can never loop forever.
const MAX_PAGES = 200
// Leave room under the account-wide 12 listings/minute for other devices.
const REPAIR_PAGES_PER_SYNC = 5
// Per-id document lookups one background sync may issue (new / bucket-moved ids).
// Bounds the repair burst after a mass remote change; the remainder stays
// "missing" in the next tick's census diff and converges on later ticks.
const MAX_CENSUS_LOOKUPS = 200
// Local tasks missing from the census that one sync may check before deleting.
// The rest are kept and checked by later syncs.
const MAX_MISSING_CHECKS = 50
// --- FIX (ii): the embedding-eviction DI seam --------------------------------

/** One locally hard-deleted task, handed to the deletion listener so the caller
 *  can evict it from the in-memory embedding index. Mirrors the storage source. */
export type TaskDeletion = { source: 'action_item'; id: number }
export type TaskDeletionListener = (deleted: TaskDeletion[]) => void

// Default no-op: the engine works standalone; app startup injects the real evictor.
let deletionListener: TaskDeletionListener = () => {}

/** Wire the embedding index's evictor (or any observer) to every hard-delete. The
 *  engine hard-imports nothing from the embedding service — this is the only seam.
 *  Default is a no-op, so the engine is fully functional before it is wired. */
export function setTaskDeletionListener(fn: TaskDeletionListener): void {
  deletionListener = fn
}

function emitDeletions(ids: number[]): void {
  if (ids.length === 0) return
  try {
    deletionListener(ids.map((id) => ({ source: 'action_item' as const, id })))
  } catch (e) {
    console.warn('[tasks] deletion listener threw:', errName(e))
  }
}

// --- Module state ------------------------------------------------------------
let retrying = false
// The throttled background sync (census-based). `lastSyncAt` stamps at sync START
// (after the session check) so a run in flight can't be double-scheduled; a
// FAILED run relaxes the stamp by SYNC_RETRY_MS so freshness retries are bounded
// but frequent enough to heal an offline→online transition.
let lastSyncAt = 0
let backgroundSyncInFlight: Promise<void> | null = null
let reconcileInFlight: Promise<void> | null = null
let syncTimer: NodeJS.Timeout | null = null
// True once the CURRENT round served any listing/census response — those reads
// are already billed, so the failure-retry floor must not buy another round at
// 30s (that would re-bill full scans every 30s on a partially-failing backend).
let roundServedBackendRead = false

// --- Pending-delete tombstones ----------------------------------------------
// A user delete is a HARD local delete + a fire-and-forget backend DELETE. Without
// this guard, a hydrate GET that raced the delete (or ran while the DELETE was
// dropped by a 429 storm) re-inserts the row from a list that still contains it —
// the "delete then the row comes back" divergence. We tombstone the deleted
// backend_id so syncTaskActionItems skips re-inserting it until the DELETE settles.
// TTL-bounded so a lost confirmation can't wedge a row as permanently invisible.
const TOMBSTONE_TTL_MS = 10 * 60_000
const pendingDeletes = new Map<string, number>() // backendId -> expiresAt (epoch ms)
// An ambiguous delete (DELETE failed AND the verify GET was also inconclusive) is
// re-verified a few times across the TTL window, so a storm that outlasts the first
// GET still resolves before the tombstone expires. Initial verify + 3 re-verifies.
const MAX_DELETE_VERIFY_ATTEMPTS = 4
const VERIFY_BACKOFF_BASE_MS = 15_000 // 15s, 30s, 60s (+ up to 5s jitter) — inside the TTL

function tombstoneDelete(backendId: string): void {
  pendingDeletes.set(backendId, Date.now() + TOMBSTONE_TTL_MS)
}
function clearTombstone(backendId: string): void {
  pendingDeletes.delete(backendId)
}
/** True while a delete for this backend_id is unresolved. Lazily evicts on expiry. */
function isTombstoned(backendId: string): boolean {
  const expiresAt = pendingDeletes.get(backendId)
  if (expiresAt === undefined) return false
  if (expiresAt <= Date.now()) {
    pendingDeletes.delete(backendId)
    return false
  }
  return true
}

/** Drop all per-session sync state: pending-delete tombstones plus the sync /
 *  reconcile throttle stamps. Called on sign-out (core/session reset listener) so
 *  one account's in-flight deletes or throttle windows never gate the next
 *  account — a fresh sign-in syncs immediately and reconciles against its own
 *  baseline (cross-account hygiene). */
export function resetPendingDeletes(): void {
  pendingDeletes.clear()
  pendingToggles.clear()
  lockedItemSkips.clear()
  liveMissingSkips.clear()
  goneUntilCensus.clear()
  lastSyncAt = 0
}
export function __resetTombstonesForTest(): void {
  resetPendingDeletes()
}
/** Test-only: inspect whether a backend_id is currently tombstoned. */
export function __isTombstonedForTest(backendId: string): boolean {
  return isTombstoned(backendId)
}

// --- Backend item shape + mapping -------------------------------------------
// Authoritative shape from backend/routers/action_items.py `ActionItemResponse`
// (verified against source, not guessed): the LIST envelope is
// `{ action_items: [...], has_more }` (NOT `{ items }`), and the item has NO
// priority/category/tags/source/deleted fields — those stay Windows-local-only.
type BackendActionItem = {
  id: string
  description: string
  completed: boolean
  created_at?: string | null
  updated_at?: string | null
  due_at?: string | null
  conversation_id?: string | null
  sort_order?: number | null
  indent_level?: number | null
}

function toEpochMs(iso: string | null | undefined): number | null {
  if (!iso) return null
  const t = Date.parse(iso)
  return Number.isNaN(t) ? null : t
}

/** Map a backend action item → the storage `SyncActionItem` for syncTaskActionItems.
 *  `now` fills a missing created_at so the required `createdAt` is always present.
 *  Exported for the contracts/parity wire-decode conformance test. */
export function mapBackendItem(item: BackendActionItem, now: number): SyncActionItem {
  const createdAt = toEpochMs(item.created_at) ?? now
  const updatedAt = toEpochMs(item.updated_at) ?? createdAt
  return {
    backendId: item.id,
    description: item.description,
    completed: item.completed,
    conversationId: item.conversation_id ?? null,
    dueAt: toEpochMs(item.due_at),
    sortOrder: item.sort_order ?? null,
    indentLevel: item.indent_level ?? null,
    createdAt,
    updatedAt
  }
}

// --- HTTP helpers ------------------------------------------------------------

class HttpError extends Error {
  constructor(readonly status: number) {
    super(`HTTP ${status}`)
    this.name = 'HttpError'
  }
}

/** An ID census answer that cannot be trusted to list every task. */
class CensusError extends Error {
  constructor(reason: 'partial' | 'malformed' | 'wrong bucket') {
    super(`census ${reason}`)
    this.name = `CensusError (${reason})`
  }
}

/** name/status only — never a raw body (repo logging-security rule): a JSON parse
 *  error can echo a fragment of a user-data response. An HttpError surfaces its
 *  STATUS (e.g. "HTTP 401"): logging only `e.name` collapsed every backend failure
 *  to a bare "HttpError" and hid the stale-token 401s this file now refreshes. */
function errName(e: unknown): string {
  if (e instanceof HttpError) return `HTTP ${e.status}`
  return e instanceof Error ? e.name : 'Error'
}

// Shared AbortController + timer dance: caps a hung request, and composes the
// session's abort signal so a sign-out kills every in-flight request at once.
async function withTimeout<T>(
  ms: number,
  fn: (signal: AbortSignal) => Promise<T>,
  external?: AbortSignal
): Promise<T> {
  const ctrl = new AbortController()
  const onExternalAbort = (): void => ctrl.abort()
  const timer = setTimeout(() => ctrl.abort(), ms)
  if (external?.aborted) ctrl.abort()
  else external?.addEventListener('abort', onExternalAbort, { once: true })
  try {
    return await fn(ctrl.signal)
  } finally {
    clearTimeout(timer)
    external?.removeEventListener('abort', onExternalAbort)
  }
}

// electron net.fetch uses Chromium's network stack (proxy/TLS aware) — same path
// as aiUserProfile/service.ts. `body` is JSON-encoded when present.
//
// fetchWithFreshToken (core/session) wraps every call with pull-based token
// freshness: it hands the fetch closure the CURRENT session (so the retry uses a
// freshly pulled token, not the one captured at operation start), pre-empts a
// doomed 401 when the cached token is already expired, and on a 401 pulls a fresh
// token and retries once. The per-attempt timeout + session abort still compose
// via withTimeout, once per attempt.
async function apiFetch(
  method: string,
  path: string,
  body: unknown,
  external?: AbortSignal,
  createKey?: string
): Promise<Response> {
  return fetchWithFreshToken(
    (session) =>
      withTimeout(
        REQUEST_TIMEOUT_MS,
        (signal) =>
          net.fetch(`${session.apiBase}${path}`, {
            method,
            headers: {
              Authorization: `Bearer ${session.token}`,
              'Content-Type': 'application/json',
              ...(createKey ? { 'Idempotency-Key': createKey } : {})
            },
            body: body !== undefined ? JSON.stringify(body) : undefined,
            signal
          }),
        external
      ),
    rateLimitKey(method, path)
  )
}

/** Stable request key for the 429-storm tracker's distinct-path rule: method +
 *  path with the query dropped and any trailing action-item id collapsed to :id,
 *  so all deletes/patches share one key while list vs census vs create vs by-id
 *  stay distinct. The static `ids` segment must NOT collapse (it is the census
 *  endpoint, not an action-item id). */
function rateLimitKey(method: string, path: string): string {
  const pathname = path.split('?')[0].replace(/(\/v1\/action-items)\/(?!ids$)[^/]+$/, '$1/:id')
  return `${method} ${pathname}`
}

/** Page one bucket's listing; the envelope is `{ action_items, has_more }`. The
 *  backend picks the page by creation time, newest first, only when a start date is
 *  given, so `newestFirst` sends one that every task passes. */
async function fetchPage(
  completed: boolean,
  offset: number,
  external?: AbortSignal,
  newestFirst = false
): Promise<{ items: BackendActionItem[]; hasMore: boolean; truncated: boolean }> {
  const q = new URLSearchParams({ limit: String(PAGE_LIMIT), offset: String(offset) })
  q.set('completed', String(completed))
  if (newestFirst) q.set('start_date', '2000-01-01T00:00:00Z')
  // Stamp BEFORE the round-trip: aborting at REQUEST_TIMEOUT_MS leaves the
  // Cloud Run worker running until HTTP_GET_TIMEOUT (30s). Treating that as
  // "already billed" prevents a 30s retry of the same dual-bucket populate.
  roundServedBackendRead = true
  const res = await apiFetch('GET', `/v1/action-items?${q.toString()}`, undefined, external)
  if (!res.ok) throw new HttpError(res.status)
  const json = (await res.json()) as {
    action_items?: BackendActionItem[]
    has_more?: boolean
    truncated?: boolean
  } | null
  if (!Array.isArray(json?.action_items) || typeof json.has_more !== 'boolean') {
    throw new Error('Invalid task page')
  }
  return {
    items: json.action_items,
    hasMore: json.has_more,
    truncated: json.truncated === true || res.headers.get('x-omi-list-truncated') === 'true'
  }
}

/** Merge backend rows into the local store. Returns whether anything changed. */
function mergeItems(items: BackendActionItem[]): boolean {
  if (items.length === 0) return false
  const now = Date.now()
  const res = syncTaskActionItems(
    items.map((i) => mapBackendItem(i, now)),
    { now, isTombstoned }
  )
  return res.inserted + res.updated + res.adopted > 0
}

/** Page an entire listing (until has_more is false). Bails if the session epoch
 *  moved mid-paging. Used only for explicit refresh. Pages read before a failure
 *  stay in `out`. The backend hard-caps a listing at 2000 docs and reports
 *  has_more=false AT the cap, so a "complete" fetchAll can silently be truncated on
 *  large accounts — which is exactly why removeMissingTasks starts from the
 *  (uncapped) census, not the listing. */
async function fetchAll(
  completed: boolean,
  epoch: number,
  out: BackendActionItem[],
  external?: AbortSignal
): Promise<void> {
  let offset = 0
  for (let page = 0; page < MAX_PAGES; page++) {
    if (getSessionEpoch() !== epoch) return
    const { items, hasMore, truncated } = await fetchPage(completed, offset, external)
    out.push(...items)
    // Keep usable rows, but never checkpoint or reconcile an interrupted listing.
    if (truncated || (hasMore && items.length === 0)) throw new Error('Incomplete task page')
    if (!hasMore) return
    offset += items.length
  }
  throw new Error('Task listing exceeded page limit')
}

/** One bucket of the ID census: `GET /v1/action-items/ids?completed=<bucket>`.
 *  Returns the NON-deleted ids in that completion bucket (an un-paged, uncapped
 *  select-projection stream: no document bodies cross the wire). COST: 1 Firestore
 *  Read Op per collection doc per call (projection trims payload, not Read Ops),
 *  so a round = 2 collection scans. Throws on any failed, partial, malformed or
 *  wrong-bucket answer: an id left out by mistake would make its local task look
 *  deleted. */
async function fetchIdCensus(completed: boolean, external?: AbortSignal): Promise<string[]> {
  const res = await apiFetch(
    'GET',
    `/v1/action-items/ids?completed=${completed}`,
    undefined,
    external
  )
  roundServedBackendRead = true // a response arrived — its reads are billed
  if (!res.ok) throw new HttpError(res.status)
  if (res.headers.get('x-omi-list-truncated') === 'true') throw new CensusError('partial')
  const json = (await res.json()) as { ids?: unknown; completed_scope?: unknown } | null
  const ids = json?.ids
  if (!Array.isArray(ids) || !ids.every((id) => typeof id === 'string' && id !== '')) {
    throw new CensusError('malformed')
  }
  if (json?.completed_scope !== completed) throw new CensusError('wrong bucket')
  return ids
}

/** The ID census: one list per bucket, or null for a bucket the backend could not
 *  list completely. */
interface Census {
  incomplete: string[] | null
  completed: string[] | null
}

async function fetchCensus(external?: AbortSignal): Promise<Census> {
  const bucket = async (completed: boolean): Promise<string[] | null> => {
    try {
      return await fetchIdCensus(completed, external)
    } catch (e) {
      // A long list can outlast this client's own timeout before the backend's 503.
      const timedOut = e instanceof Error && e.name === 'AbortError' && !external?.aborted
      const serverError = e instanceof HttpError && e.status >= 500
      // Offline, signed out or rate limited: more requests would fail too.
      if (!timedOut && !serverError && !(e instanceof CensusError)) throw e
      recordFallback({
        component: 'backend_fetch',
        from: 'id_census',
        to: 'none',
        reason: serverError ? 'http_5xx' : timedOut ? 'timeout' : 'other',
        outcome: 'degraded'
      })
      return null
    }
  }
  return { incomplete: await bucket(false), completed: await bucket(true) }
}

// Ids whose per-id GET returned 402 (backend: locked behind a paid plan — the
// document is listed truncated but never readable by id). Re-fetching such an id
// every round is a permanent zombie that also starves MAX_CENSUS_LOOKUPS, so
// skip it for a TTL; a plan change re-enables it, and a sign-out clears the
// cache entirely.
const LOCKED_SKIP_TTL_MS = 60 * 60_000
const TASK_NOT_FOUND = 'Action item not found' // backend routers/action_items.py
const lockedItemSkips = new Map<string, number>()
// Local ids the census leaves out although the task still exists, so they are not
// checked again every round.
const LIVE_MISSING_SKIP_TTL_MS = 60 * 60_000
const liveMissingSkips = new Map<string, number>()
// Ids the backend says are gone, held until a round with a complete census deletes them.
const goneUntilCensus = new Set<string>()

/** Fetch one action item by id (authoritative doc for a census-new, bucket-moved
 *  or missing id). Returns 'gone' only when the backend says the task does not
 *  exist; a 404 from anything else in between is a failure like any other. Returns
 *  'locked' on 402 (negative-cached so the round stops paying for it). Rethrows
 *  other failures so the caller can skip that id without aborting. */
async function fetchItemById(
  backendId: string,
  external?: AbortSignal
): Promise<BackendActionItem | 'gone' | 'locked'> {
  const res = await apiFetch(
    'GET',
    `/v1/action-items/${encodeURIComponent(backendId)}`,
    undefined,
    external
  )
  if (res.status === 404) {
    const body = (await res.json().catch(() => null)) as { detail?: unknown } | null
    if (body?.detail === TASK_NOT_FOUND) return 'gone'
  }
  if (res.status === 402) {
    lockedItemSkips.set(backendId, Date.now() + LOCKED_SKIP_TTL_MS)
    return 'locked'
  }
  if (!res.ok) throw new HttpError(res.status)
  return (await res.json()) as BackendActionItem
}

// --- Renderer notification ---------------------------------------------------

/** Tell every window the local task store changed, so the renderer re-fetches.
 *  Mirrors the `conversations:changed` broadcast. */
function broadcastTasksChanged(): void {
  for (const w of BrowserWindow.getAllWindows()) {
    if (!w.isDestroyed()) w.webContents.send('tasks:changed')
  }
}

/** Tell the renderer a task mutation the user saw did NOT stick, so it can surface a
 *  toast instead of failing silently. Payload carries the op + a display message.
 *  (The delete path's renderer catch was dead code — the IPC resolves before the
 *  background DELETE runs — so this is the only honest failure signal for it.) */
function emitTaskOpFailed(failure: TaskOpFailure): void {
  for (const w of BrowserWindow.getAllWindows()) {
    if (!w.isDestroyed()) w.webContents.send('tasks:opFailed', failure)
  }
}

// --- Backend body builders ---------------------------------------------------

/** POST body for a create (backend `CreateActionItemRequest`). due_at is ISO or
 *  omitted; priority/category/tags/source have no backend field. */
function createBody(fields: {
  description: string
  completed?: boolean
  dueAt?: number | null
  conversationId?: string | null
}): Record<string, unknown> {
  const body: Record<string, unknown> = {
    description: fields.description,
    completed: fields.completed ?? false,
    conversation_id: fields.conversationId ?? null
  }
  if (fields.dueAt != null) body.due_at = new Date(fields.dueAt).toISOString()
  return body
}

/** PATCH body for an edit (backend `UpdateActionItemRequest`). An explicit null
 *  due_at clears it. */
function updateBody(edit: TaskEdit): Record<string, unknown> {
  const body: Record<string, unknown> = {}
  if (edit.description !== undefined) body.description = edit.description
  if (edit.dueAt !== undefined)
    body.due_at = edit.dueAt != null ? new Date(edit.dueAt).toISOString() : null
  return body
}

// --- Reconcile ---------------------------------------------------------------

/** Hard-delete synced local tasks that no longer exist on the backend. Being absent
 *  from the census is only a hint: the two buckets are read one after the other, so
 *  a task reopened in between is in neither. Each missing task is therefore looked
 *  up, and only one the backend says is gone is deleted. A task that still exists
 *  is updated from its current state; one that cannot be checked is kept. When one
 *  bucket could not be listed, only the other bucket's tasks can be missing: they are
 *  still updated, so a task that moved buckets arrives, but nothing is deleted.
 *  FIX (ii): evict the deleted ids. */
async function removeMissingTasks(
  census: Census,
  epoch: number,
  external?: AbortSignal
): Promise<void> {
  if (isBackendDegraded()) return
  const now = Date.now()
  const complete = census.incomplete !== null && census.completed !== null
  if (complete) goneUntilCensus.clear()
  const listed = new Set([...(census.incomplete ?? []), ...(census.completed ?? [])])
  const skipped = (id: string): boolean =>
    goneUntilCensus.has(id) ||
    (liveMissingSkips.get(id) ?? 0) > now ||
    (lockedItemSkips.get(id) ?? 0) > now
  const missing = getSyncedActionItemIds()
    .filter((row) => (row.completed ? census.completed : census.incomplete) !== null)
    .map((row) => row.backendId)
    .filter((id) => !listed.has(id) && !skipped(id))
  let changed = false
  for (const id of missing.slice(0, MAX_MISSING_CHECKS)) {
    let current: BackendActionItem | 'gone' | 'locked'
    try {
      current = await fetchItemById(id, external)
    } catch (e) {
      console.warn('[tasks] missing-task check failed (kept local):', errName(e))
      if (e instanceof HttpError) continue
      break // no connection: the other checks would fail too
    }
    if (getSessionEpoch() !== epoch) return
    if (current === 'gone' && !complete) {
      goneUntilCensus.add(id)
    } else if (current === 'gone') {
      const deleted = deleteActionItemByBackendId(id)
      emitDeletions(deleted)
      changed ||= deleted.length > 0
    } else if (current !== 'locked') {
      liveMissingSkips.set(id, now + LIVE_MISSING_SKIP_TTL_MS)
      if (mergeItems([current])) changed = true
    }
  }
  if (changed) broadcastTasksChanged()
}

// --- One-time versioned full sync -------------------------------------------

/** Derive the uid from the Firebase token's `user_id`/`sub` claim (decode, not
 *  verify — the value only keys a local flag). Same idiom as ipc/omiListen.ts. */
function uidFromToken(token: string): string | null {
  try {
    const payload = JSON.parse(
      Buffer.from(token.split('.')[1] ?? '', 'base64').toString('utf8')
    ) as Record<string, unknown>
    const uid = payload.user_id ?? payload.sub
    return typeof uid === 'string' && uid.length > 0 ? uid : null
  } catch {
    return null
  }
}

/** Page both buckets for an explicit user reconcile. Pages that arrived
 *  are merged and shown even when a later one fails. Nothing is written
 *  after a session change (never write one account's data into the next account's DB).
 *
 *  The backend hard-caps a listing at 2000 docs. Tail rows past it simply stay "new"
 *  in the next background diff and backfill via per-id fetches. */
async function syncAllContent(epoch: number, external?: AbortSignal): Promise<void> {
  const items: BackendActionItem[] = []
  try {
    await fetchAll(false, epoch, items, external)
    await fetchAll(true, epoch, items, external)
  } finally {
    if (getSessionEpoch() === epoch && mergeItems(items)) broadcastTasksChanged()
  }
}

// app_meta survives sign-out. Keep only fingerprints while the repair runs,
// never the task IDs or bodies. Replace the checkpoint with '1' when done.
function repairFingerprint(id: string): string {
  return createHash('sha256').update(id).digest('base64url')
}

type RepairProgress = { bucket: 'open' | 'done' | 'verify'; offset: number; seen: string[] }

/** Repair stale content that the ID census alone cannot detect. Commit each
 *  page before advancing the cursor. Verify coverage against the census even
 *  after both listings end: offsets can shift and the server caps each list. */
async function repairTaskPages(
  session: BackendSession,
  epoch: number,
  external?: AbortSignal
): Promise<{ key: string; seen: Set<string> } | undefined> {
  const uid = uidFromToken(session.token)
  if (!uid) return
  const key = `tasksFullSyncCompleted_v3_${uid}`
  const progress = getAppMeta(key)
  if (progress === '1') return
  const cursor: RepairProgress = progress
    ? JSON.parse(progress)
    : { bucket: 'open', offset: 0, seen: [] }
  for (let page = 0; page < REPAIR_PAGES_PER_SYNC && cursor.bucket !== 'verify'; page++) {
    const { items, hasMore, truncated } = await fetchPage(
      cursor.bucket === 'done',
      cursor.offset,
      external
    )
    if (getSessionEpoch() !== epoch) return
    if (mergeItems(items)) broadcastTasksChanged()
    if (truncated || (hasMore && items.length === 0)) return
    for (const item of items) cursor.seen.push(repairFingerprint(item.id))
    if (hasMore) {
      cursor.offset += items.length
    } else {
      cursor.bucket = cursor.bucket === 'open' ? 'done' : 'verify'
      cursor.offset = 0
    }
    setAppMeta(key, JSON.stringify(cursor))
  }
  return cursor.bucket === 'verify' ? { key, seen: new Set(cursor.seen) } : undefined
}

// --- Background sync (throttled, census-based) --------------------------------

/** The ONE background sync entry point. Throttled to SYNC_THROTTLE_MS and deduped
 *  (concurrent callers share the in-flight run), so local reads, the periodic
 *  timer, and window focus all funnel here without any of them being able to
 *  restore the old every-read full-listing storm. Errors are swallowed (logged
 *  name-only) — the sync is best-effort over the always-available local read. */
export function scheduleBackgroundSync(): Promise<void> {
  if (backgroundSyncInFlight) return backgroundSyncInFlight
  if (Date.now() - lastSyncAt < SYNC_THROTTLE_MS) return Promise.resolve()
  backgroundSyncInFlight = doBackgroundSync().finally(() => {
    backgroundSyncInFlight = null
  })
  return backgroundSyncInFlight
}

async function doBackgroundSync(): Promise<void> {
  const session = getBackendSession()
  if (!session) return // local-only until a session is relayed
  lastSyncAt = Date.now() // stamp at START: this run's requests are committed
  roundServedBackendRead = false
  const epoch = getSessionEpoch()
  const external = getAbortSignal()
  try {
    await retryUnsynced()
    if (getSessionEpoch() !== epoch) return
    await retryPendingEdits()
    if (getSessionEpoch() !== epoch) return
    // A refused repair page must never starve normal ID-based sync.
    let repair
    try {
      repair = await repairTaskPages(session, epoch, external)
    } catch (e) {
      console.warn('[tasks] content repair paused:', errName(e))
    }
    if (getSessionEpoch() !== epoch) return
    // ID census, one request per completion bucket. A bucket that cannot be listed
    // stops deletions this round, not the changes the other requests bring.
    const census = await fetchCensus(external)
    if (getSessionEpoch() !== epoch) return
    // Diff the census against the local synced rows: fetch documents ONLY for
    // ids that are new locally or moved buckets (a remote toggle). Unchanged
    // ids cost nothing beyond the census itself — that is the steady-state cut.
    const local = new Map(getSyncedActionItemIds().map((r) => [r.backendId, r.completed]))
    const toFetch: string[] = []
    for (const id of census.incomplete ?? []) if (local.get(id) !== false) toFetch.push(id)
    for (const id of census.completed ?? []) if (local.get(id) !== true) toFetch.push(id)
    // New and moved tasks come first. Spend only the remaining lookup budget
    // on existing rows skipped by changing offsets or the 2,000-row list cap.
    const gaps = new Set<string>()
    if (repair && census.incomplete && census.completed) {
      for (const id of [...census.incomplete, ...census.completed]) {
        if (!repair.seen.has(repairFingerprint(id))) gaps.add(id)
      }
      const queued = new Set(toFetch)
      for (const id of gaps) if (!queued.has(id)) toFetch.push(id)
    }
    const items: BackendActionItem[] = []
    // Slice AFTER dropping TTL-active locked skips, so a locked id can never
    // occupy one of the MAX_CENSUS_LOOKUPS slots and starve genuine new ids.
    const now0 = Date.now()
    const lookupQueue = toFetch.filter((id) => {
      const skipUntil = lockedItemSkips.get(id)
      if (skipUntil === undefined) return true
      if (skipUntil > now0) return false
      lockedItemSkips.delete(id)
      return true
    })
    for (const id of lookupQueue.slice(0, MAX_CENSUS_LOOKUPS)) {
      try {
        const item = await fetchItemById(id, external)
        if (typeof item === 'object') items.push(item)
      } catch (e) {
        // One unreadable document must not abort the round (Mac's stale-row
        // resolution behaves the same); the id stays "changed" in the next
        // tick's diff and is retried then.
        console.warn('[tasks] census item fetch failed (will retry next sync):', errName(e))
      }
      if (getSessionEpoch() !== epoch) return
    }
    // A no-op sync MUST stay silent: the renderer re-reads on `tasks:changed`,
    // and before this throttle every read kicked another sync — an unconditional
    // broadcast recreates that polling loop even with the throttle in place.
    if (mergeItems(items)) broadcastTasksChanged()
    if (repair && census.incomplete && census.completed) {
      for (const item of items) {
        if (gaps.delete(item.id)) repair.seen.add(repairFingerprint(item.id))
      }
      setAppMeta(
        repair.key,
        gaps.size === 0
          ? '1'
          : JSON.stringify({
              bucket: 'verify',
              offset: 0,
              seen: [...repair.seen]
            })
      )
    }
    // AFTER the per-id syncs. An id in EITHER bucket is live, so a bucket-moved row
    // whose per-id GET failed (or was cut by MAX_CENSUS_LOOKUPS) is not missing and
    // is retried next tick.
    await removeMissingTasks(census, epoch, external)
    // New tasks of a bucket without a census: its newest page.
    for (const completed of [false, true]) {
      if ((completed ? census.completed : census.incomplete) !== null) continue
      if (getSessionEpoch() !== epoch) return
      const newest = await fetchPage(completed, 0, external, true)
      if (getSessionEpoch() !== epoch) return
      if (mergeItems(newest.items)) broadcastTasksChanged()
    }
  } catch (e) {
    console.warn('[tasks] background sync failed:', errName(e))
    // Failure retry floor: allow another attempt after SYNC_RETRY_MS, not the
    // full window, so a fully-offline round heals quickly — while a 429 storm
    // still only sees ≤2 attempts/min instead of the old per-read storm. Two
    // guards: never re-stamp after a sign-out (the session reset already zeroed
    // the stamp for the next account), and never re-stamp once this round
    // SERVED a listing/census response — those reads are already billed, and a
    // 30s re-buy would re-bill the full scans on a partially-failing backend.
    if (getSessionEpoch() === epoch && !roundServedBackendRead) {
      lastSyncAt = Date.now() - SYNC_THROTTLE_MS + SYNC_RETRY_MS
    }
  }
}

// --- Reads (local-first: SQLite only; freshness is the throttled sync's job) ---

/** Incomplete tasks — the LOCAL rows, instantly. Freshness comes from the
 *  throttled background sync (≤1 per 5 min); a read never talks to the backend
 *  (subscribe to `tasks:changed` to re-fetch). */
export function listIncomplete(opts?: { limit?: number; offset?: number }): ActionItemRecord[] {
  void scheduleBackgroundSync()
  return getLocalActionItems({ completed: false, limit: opts?.limit, offset: opts?.offset })
}

/** Completed tasks — local-first, same throttled-sync contract. */
export function listCompleted(opts?: { limit?: number; offset?: number }): ActionItemRecord[] {
  void scheduleBackgroundSync()
  return getLocalActionItems({ completed: true, limit: opts?.limit, offset: opts?.offset })
}

/** Deleted tasks. NOTE: the Windows storage layer HARD-deletes user deletions and
 *  exposes no reader for `deleted = 1` rows (getLocalActionItems/getFilteredActionItems
 *  all filter `deleted = 0`), and the backend GET has no "deleted" concept. So this
 *  currently returns []. Surfacing a real "recently deleted" list needs a
 *  `getDeletedActionItems` storage wrapper (owned by the storage wave — out of this
 *  PR's scope). The channel is defined now so the renderer wave has the full contract. */
export function listDeleted(_opts?: { limit?: number; offset?: number }): ActionItemRecord[] {
  return []
}

/** Dashboard slices for the Tasks home: overdue / due-today / no-due — all active
 *  tasks, read from local (getFilteredActionItems); the throttled background sync
 *  keeps the store fresh. */
export function dashboardSlices(): TaskDashboardSlices {
  void scheduleBackgroundSync()
  const start = new Date()
  start.setHours(0, 0, 0, 0)
  const startToday = start.getTime()
  const tomorrow = new Date(startToday)
  tomorrow.setDate(tomorrow.getDate() + 1)
  const startTomorrow = tomorrow.getTime()
  return {
    overdue: getFilteredActionItems({ dueBefore: startToday }),
    today: getFilteredActionItems({ dueAfter: startToday, dueBefore: startTomorrow }),
    noDue: getFilteredActionItems({ dueIsNull: true })
  }
}

// --- Optimistic write-through ------------------------------------------------
/** Create a task: insert locally (unsynced) and return the row immediately; POST in
 *  the background. On success stamp it synced with the backend id. On FAILURE it
 *  stays unsynced (retried at the next background sync) — never reverted. */
export function createTask(fields: TaskCreateFields): ActionItemRecord {
  const now = Date.now()
  const rec = insertLocalActionItem({
    description: fields.description,
    completed: fields.completed ?? false,
    source: fields.source ?? 'manual',
    conversationId: fields.conversationId ?? null,
    priority: fields.priority ?? null,
    category: fields.category ?? null,
    tags: fields.tags,
    dueAt: fields.dueAt ?? null,
    createdAt: now,
    updatedAt: now
  })
  void pushCreate(rec, getSessionEpoch()).then((changed) => {
    if (changed) broadcastTasksChanged()
  })
  broadcastTasksChanged()
  return rec
}

// A response can be lost after the server commits. The row id survives a
// restart; a new database gets its own namespace even if ids start over.
function taskCreateKey(row: ActionItemRecord, session: BackendSession): string {
  const key = 'taskCreateNamespace'
  let namespace = getAppMeta(key)
  if (!namespace) {
    namespace = randomUUID()
    setAppMeta(key, namespace)
  }
  return createHash('sha256')
    .update(JSON.stringify([namespace, uidFromToken(session.token), row.id, row.createdAt]))
    .digest('hex')
}

async function pushCreate(row: ActionItemRecord, epoch: number): Promise<boolean> {
  const session = getBackendSession()
  if (!session) return false
  try {
    const res = await apiFetch(
      'POST',
      '/v1/action-items',
      createBody(row),
      getAbortSignal(),
      taskCreateKey(row, session)
    )
    if (!res.ok) throw new HttpError(res.status)
    const created = (await res.json()) as BackendActionItem
    if (getSessionEpoch() !== epoch || !created?.id) return false
    markSyncedActionItem(row.id, created.id, Date.now())
    return true
  } catch (e) {
    console.warn('[tasks] create sync failed (kept local, will retry):', errName(e))
    return false
  }
}

// IPC returns before PATCH settles. A second click can undo an optimistic
// change that never reached the server. Only the last queued toggle owns the UI.
type ToggleState = { epoch: number; confirmed: boolean; pending: number }
const pendingToggles = new Map<string, ToggleState>()

/** Toggle completion: flip locally, PATCH in the background. On success absorb the
 *  server echo; on FAILURE REVERT the local completion (Mac behavior). */
export function toggleTask(backendId: string, completed: boolean): void {
  updateCompletionStatus(backendId, completed, Date.now())
  broadcastTasksChanged()
  const previous = pendingToggles.get(backendId)
  const epoch = getSessionEpoch()
  const state = previous?.epoch === epoch ? previous : { epoch, confirmed: !completed, pending: 0 }
  state.pending++
  pendingToggles.set(backendId, state)
  void inTaskOrder(backendId, async () => {
    try {
      await pushToggle(backendId, completed, state)
    } finally {
      if (--state.pending === 0 && pendingToggles.get(backendId) === state) {
        pendingToggles.delete(backendId)
      }
    }
  })
  // Event-driven promote (Mac TasksStore.swift:1225): completing a task vacates a
  // slot, so pull the top staged task up. ONLY on complete (not un-complete), like
  // Mac. Deviation: UNGATED — Mac gates on `source contains "screenshot"`, but the
  // Windows call site has only `backendId` (`source` isn't hydrated from the backend
  // LIST), and the gate only skips one debounced POST that returns {promoted:false}
  // when nothing is staged. Fire-and-forget (`void`): cannot slow or fail the
  // toggle, cannot regress the revert-on-failure path (promoteIfNeeded is internally
  // error-guarded and never rejects).
  if (completed) void promoteIfNeeded()
}

/** Store the server's answer to a change of one task. The task may have been deleted since,
 *  so this never adds it back. */
function absorbEcho(item: BackendActionItem): void {
  const now = Date.now()
  syncTaskActionItems([mapBackendItem(item, now)], { now, isTombstoned, onlyExisting: true })
}

async function pushToggle(
  backendId: string,
  completed: boolean,
  state: ToggleState
): Promise<void> {
  const { epoch } = state
  const session = getBackendSession()
  if (!session) return
  const external = getAbortSignal()
  try {
    // This request moves the task's updated_at, the only proof of whether an unanswered
    // edit arrived. Settle that first.
    const uid = taskOwner()
    if (uid && getPendingEdits(uid, backendId).some((e) => e.inDoubt)) {
      if (!(await sendEdits(backendId, epoch))) throw new Error('unanswered edit')
      if (getSessionEpoch() !== epoch) return
    }
    if (isTombstoned(backendId)) return // deleted while this waited its turn
    const res = await apiFetch(
      'PATCH',
      `/v1/action-items/${encodeURIComponent(backendId)}`,
      { completed },
      external
    )
    if (!res.ok) throw new HttpError(res.status)
    const item = (await res.json()) as BackendActionItem
    if (getSessionEpoch() !== epoch) return
    state.confirmed = item.completed
    if (state.pending > 1) return
    absorbEcho(item)
    broadcastTasksChanged()
  } catch (e) {
    console.warn('[tasks] toggle sync failed — reverting:', errName(e))
    // Re-check the epoch: never revert into a different user's DB after sign-out.
    if (getSessionEpoch() !== epoch || state.pending > 1) return
    updateCompletionStatus(backendId, state.confirmed, Date.now())
    broadcastTasksChanged()
  }
}

// --- Task edits ---------------------------------------------------------------
// The ID census never sees an in-place edit, so an edit the server did not take is kept in
// task_pending_edits and sent again. A resend must not undo a newer change from another
// device, and neither must a first send from a list that was out of date: every send reads
// the task first and writes a field only when the server still holds what it held before
// this edit; otherwise the server's value stays and the person is told. After a lost answer the value alone cannot show that (the
// other device may have set it back), so the task's updated_at has to match too.
// The route takes no expected version: a change made between that read and the write is
// still overwritten. Closing that needs a precondition on the server.

const OWNER_KEY = 'tasksOwnerUid'

/** The account the local tasks belong to; while signed out, the last one that was signed
 *  in (a different account signing in wipes the local tasks). */
function taskOwner(): string | null {
  const session = getBackendSession()
  if (!session) return getAppMeta(OWNER_KEY)
  const uid = uidFromToken(session.token)
  if (uid && getAppMeta(OWNER_KEY) !== uid) setAppMeta(OWNER_KEY, uid)
  return uid
}

// One request at a time per task, so two saves cannot arrive in the wrong order.
const taskQueues = new Map<string, Promise<void>>()

function inTaskOrder(backendId: string, job: (epoch: number) => Promise<unknown>): Promise<void> {
  const epoch = getSessionEpoch()
  const run = (taskQueues.get(backendId) ?? Promise.resolve())
    .then(async () => {
      if (getSessionEpoch() === epoch) await job(epoch)
    })
    .catch((e) => console.warn('[tasks] task request failed:', errName(e)))
    .finally(() => {
      if (taskQueues.get(backendId) === run) taskQueues.delete(backendId)
    })
  taskQueues.set(backendId, run)
  return run
}

/** Edit task fields: apply locally and send the fields the server holds in the background.
 *  Until the server has them, the edit waits in task_pending_edits (also while signed out). */
export function updateTask(backendId: string, fields: TaskUpdateFields): void {
  const edit: TaskEdit = {}
  if (fields.description !== undefined) edit.description = fields.description
  if (fields.clearDueAt) edit.dueAt = null
  else if (fields.dueAt !== undefined) edit.dueAt = fields.dueAt
  const uid = taskOwner()
  if (uid) savePendingEdits(uid, backendId, edit)
  updateActionItemFields(backendId, fields, Date.now())
  broadcastTasksChanged()
  if (fields.completed !== undefined) toggleTask(backendId, fields.completed)
  if (Object.keys(edit).length > 0)
    void inTaskOrder(backendId, (epoch) => sendEdits(backendId, epoch))
}

/** Whether the server still holds what it held before this edit, or our own earlier send. */
function isUnchangedSince(edit: PendingEdit, server: SyncActionItem): boolean {
  const theirs = server[edit.field] ?? null
  if (!edit.inDoubt) return theirs === edit.base
  return server.updatedAt === edit.inDoubt.serverUpdatedAt || theirs === edit.inDoubt.value
}

/** Send a task's waiting edits. False means the server could not be reached or is busy, so
 *  asking for other tasks is no use either. */
async function sendEdits(backendId: string, epoch: number): Promise<boolean> {
  const uid = taskOwner()
  if (!uid || !getBackendSession()) return false
  // Deleting a task removes its rows, so look again after every wait.
  const waiting = (): PendingEdit[] =>
    isTombstoned(backendId) ? [] : getPendingEdits(uid, backendId)
  if (waiting().length === 0) return true
  const external = getAbortSignal()
  const path = `/v1/action-items/${encodeURIComponent(backendId)}`
  let refused = false
  try {
    const read = await apiFetch('GET', path, undefined, external)
    if (read.status === 402) lockedItemSkips.set(backendId, Date.now() + LOCKED_SKIP_TTL_MS)
    if (!read.ok && read.status !== 404) throw new HttpError(read.status)
    let item = read.ok ? ((await read.json()) as BackendActionItem) : null
    if (getSessionEpoch() !== epoch) return false
    const edits = waiting()
    if (edits.length === 0) return true // deleted during the read
    if (!item) {
      edits.forEach(dropPendingEdit) // deleted on another device
      return true
    }
    lockedItemSkips.delete(backendId)
    const server = mapBackendItem(item, Date.now())
    const reaching = edits.filter((e) => (server[e.field] ?? null) !== e.value)
    const sent = reaching.filter((e) => isUnchangedSince(e, server))
    edits.filter((e) => !reaching.includes(e)).forEach(dropPendingEdit)
    const lost = reaching.filter((e) => !sent.includes(e))
    if (sent.length > 0) {
      for (const e of sent) markEditSent(e, server[e.field] ?? null, server.updatedAt ?? 0)
      const body = updateBody(Object.fromEntries(sent.map((e) => [e.field, e.value])))
      const res = await apiFetch('PATCH', path, body, external)
      if (getSessionEpoch() !== epoch) return false
      const edits = waiting()
      if (edits.length === 0) return true // deleted while the request was out
      if (res.status === 404) {
        edits.forEach(dropPendingEdit) // deleted on another device since the read
        return true
      }
      if (!res.ok) {
        // Only a 4xx proves the write did not happen: a 5xx can come after it.
        if (res.status >= 400 && res.status < 500 && res.status !== 408)
          for (const e of sent) answerEdit(e, false)
        refused = [400, 409, 422].includes(res.status) // sending it again cannot help
        if (!refused) throw new HttpError(res.status)
        lost.push(...sent)
      } else {
        item = (await res.json()) as BackendActionItem
        if (getSessionEpoch() !== epoch) return false
        if (waiting().length === 0) return true // deleted while the answer was read
        for (const e of sent) answerEdit(e, true)
      }
    }
    if (lost.length > 0) {
      lost.forEach(dropPendingEdit)
      const newer = waiting().map((e) => e.field) // typed while the request was out
      const gone = lost.filter((e) => !newer.includes(e.field))
      // The store shields a fresh local edit from older server rows; this one lost.
      const kept = Object.fromEntries(gone.map((e) => [e.field, server[e.field] ?? null]))
      updateActionItemFields(backendId, kept as TaskEdit, server.updatedAt ?? undefined)
      emitTaskOpFailed({
        op: 'update',
        message: refused
          ? 'Could not save your task edit.'
          : 'This task was changed on another device. That change was kept.'
      })
    }
    absorbEcho(item)
    broadcastTasksChanged()
    return true
  } catch (e) {
    console.warn('[tasks] update sync failed (kept, will retry):', errName(e))
    return e instanceof HttpError && e.status < 500 && ![401, 408, 429].includes(e.status)
  }
}

/** Send every waiting edit of this account again. Ends at the first sign that the server is
 *  unreachable or busy, so an outage costs one request however many edits wait. */
async function retryPendingEdits(evenLocked = false): Promise<void> {
  const uid = taskOwner()
  if (!uid) return
  const epoch = getSessionEpoch()
  for (const backendId of new Set(getPendingEdits(uid).map((e) => e.backendId))) {
    if (!evenLocked && (lockedItemSkips.get(backendId) ?? 0) > Date.now()) continue
    let answered = false
    await inTaskOrder(backendId, async (e) => {
      answered = await sendEdits(backendId, e)
    })
    if (!answered || getSessionEpoch() !== epoch) return
  }
}

/** Delete a task: HARD-delete locally, with its waiting edits, and evict its embeddings (FIX ii), then DELETE
 *  in the background. On FAILURE keep the local deletion (Mac behavior) — the row is
 *  already gone locally. */
export function deleteTask(backendId: string): void {
  // Tombstone AFTER the local delete SUCCEEDS (so a delete that throws leaves no
  // stuck tombstone) but BEFORE any broadcast/hydrate — this is all synchronous, so
  // nothing can interleave and resurrect the row in the gap (see pendingDeletes).
  const deletedIds = deleteActionItemByBackendId(backendId, 'user')
  tombstoneDelete(backendId)
  emitDeletions(deletedIds)
  broadcastTasksChanged()
  void pushDelete(backendId, getSessionEpoch())
  // Event-driven promote (Mac TasksStore.swift:1410): a delete frees a slot — pull
  // the top staged task up. Ungated + fire-and-forget, same rationale as toggleTask.
  void promoteIfNeeded()
}

async function pushDelete(backendId: string, epoch: number): Promise<void> {
  const session = getBackendSession()
  if (!session) return // offline: tombstone holds; a later reconcile/launch resolves it
  const external = getAbortSignal()
  try {
    const res = await apiFetch(
      'DELETE',
      `/v1/action-items/${encodeURIComponent(backendId)}`,
      undefined,
      external
    )
    // 204 on success; 404 = already gone on the server — both confirm the row is
    // gone, so retire the tombstone and keep the local deletion.
    if (res.ok || res.status === 404) {
      clearTombstone(backendId)
      return
    }
    // Ambiguous (429 storm / 5xx / other 4xx): the DELETE may or may not have
    // landed. Verify against the backend before deciding, so we never leave a zombie.
    await verifyDeleteOutcome(backendId, epoch, external)
  } catch (e) {
    // Network drop / timeout — also ambiguous. Verify if the session still stands.
    console.warn('[tasks] delete request failed, verifying:', errName(e))
    if (getSessionEpoch() !== epoch) return
    await verifyDeleteOutcome(backendId, epoch, external)
  }
}

/** Honestly restore a task whose delete failed but which is still on the server:
 *  re-insert it through the normal sync path and tell the user, so a failed delete
 *  is never a silent zombie. Clears the tombstone FIRST so the guard doesn't block
 *  our own insert. */
function restoreDeletedRow(backendId: string, item: BackendActionItem): void {
  clearTombstone(backendId)
  const now = Date.now()
  syncTaskActionItems([mapBackendItem(item, now)], { now, isTombstoned })
  broadcastTasksChanged()
  emitTaskOpFailed({ op: 'delete', message: 'Could not delete task — it has been restored.' })
}

/**
 * Resolve an ambiguous delete: GET the item by id.
 *   - 404 → the delete actually stuck → keep it deleted, retire the tombstone.
 *   - 200 → it's still on the server → the delete failed → RESTORE the row and tell
 *     the user. Overrides the engine's usual keep-local-deleted asymmetry, which only
 *     holds when the delete definitively succeeded.
 *   - inconclusive (still 429/5xx) or the GET itself threw → schedule a bounded,
 *     epoch-guarded, jittered RE-VERIFY (a storm that outlasts the first GET still
 *     resolves before the tombstone TTL-expires). On exhaustion the tombstone is left
 *     to TTL-expire — we never confirmed the row still exists, so a spurious restore
 *     would show a phantom for a genuinely-deleted task; the re-verify window covers
 *     transient storms, and a total outage spanning the whole TTL is the residual.
 */
async function verifyDeleteOutcome(
  backendId: string,
  epoch: number,
  external?: AbortSignal,
  attempt = 0
): Promise<void> {
  try {
    const res = await apiFetch(
      'GET',
      `/v1/action-items/${encodeURIComponent(backendId)}`,
      undefined,
      external
    )
    if (getSessionEpoch() !== epoch) return
    if (res.status === 404) {
      clearTombstone(backendId) // delete stuck after all
      return
    }
    if (res.ok) {
      const item = (await res.json()) as BackendActionItem
      if (getSessionEpoch() !== epoch) return
      restoreDeletedRow(backendId, item)
      return
    }
    scheduleDeleteReVerify(backendId, epoch, attempt, res.status)
  } catch (e) {
    if (getSessionEpoch() !== epoch) return
    scheduleDeleteReVerify(backendId, epoch, attempt, errName(e))
  }
}

/** Schedule the next re-verify of an inconclusive delete, or give up (keeping the
 *  tombstone to TTL-expire) once the attempt budget is spent. The timer re-checks the
 *  epoch and that the tombstone is still live before firing, so a sign-out / account
 *  switch or an already-resolved delete self-cancels it. */
function scheduleDeleteReVerify(
  backendId: string,
  epoch: number,
  attempt: number,
  reason: number | string
): void {
  const next = attempt + 1
  if (next >= MAX_DELETE_VERIFY_ATTEMPTS) {
    console.warn('[tasks] delete verify exhausted (tombstone will TTL-expire):', backendId, reason)
    return
  }
  const delayMs = VERIFY_BACKOFF_BASE_MS * 2 ** attempt + Math.random() * 5_000
  setTimeout(() => {
    if (getSessionEpoch() !== epoch) return // account switch — drop
    if (!isTombstoned(backendId)) return // already resolved or reset
    void verifyDeleteOutcome(backendId, getSessionEpoch(), getAbortSignal(), next)
  }, delayMs)
}

// --- Retry unsynced creates --------------------------------------------------

/** Re-POST every unsynced local create (a create whose background POST never
 *  landed — offline at creation, or app killed before markSynced). Guarded against
 *  re-entry. Called at the start of each background sync and explicit reconcile. */
export async function retryUnsynced(): Promise<void> {
  if (retrying) return
  const session = getBackendSession()
  if (!session) return
  retrying = true
  try {
    const epoch = getSessionEpoch()
    let changed = false
    for (const row of getUnsyncedActionItems()) {
      if (getSessionEpoch() !== epoch) break
      if (await pushCreate(row, epoch)) changed = true
    }
    if (changed) broadcastTasksChanged()
  } finally {
    retrying = false
  }
}

// --- Public reconcile (IPC `tasks:reconcile`) --------------------------------

/** EXPLICIT user refresh (the Tasks page refresh button): the strong path — full
 *  paged listings of both buckets with forced reconciles. Rare by construction
 *  (a user action), so the full-document cost is acceptable here and ONLY here;
 *  it is also the one path that reliably picks up in-place remote EDITS (renames,
 *  due-date changes) the ID census cannot see. Deduped and epoch-guarded like the
 *  background sync. */
export function reconcile(): Promise<void> {
  if (reconcileInFlight) return reconcileInFlight
  reconcileInFlight = doReconcile().finally(() => {
    reconcileInFlight = null
  })
  return reconcileInFlight
}

async function doReconcile(): Promise<void> {
  const session = getBackendSession()
  if (!session) return
  const epoch = getSessionEpoch()
  const external = getAbortSignal()
  try {
    await retryUnsynced()
    if (getSessionEpoch() !== epoch) return
    await retryPendingEdits(true)
    if (getSessionEpoch() !== epoch) return
    await syncAllContent(epoch, external)
    if (getSessionEpoch() !== epoch) return
    // Fresh data just landed under the user's eyes: restart the background
    // window so the timer doesn't immediately census over it.
    lastSyncAt = Date.now()
    const census = await fetchCensus(external)
    if (getSessionEpoch() !== epoch) return
    await removeMissingTasks(census, epoch, external)
  } catch (e) {
    console.warn('[tasks] reconcile failed:', errName(e))
  }
}

// --- Periodic timer ------------------------------------------------------------

/** Start the background-sync interval (idempotent). Wired once at app startup;
 *  ticks are session-gated and throttled, so a signed-out app does nothing. The
 *  interval IS the remote-change visibility bound: adds / deletes / toggles made
 *  on other surfaces appear within one interval; in-place edits appear on the
 *  explicit reconcile. */
export function startTaskBackgroundSync(): void {
  if (syncTimer) return
  syncTimer = setInterval(() => {
    void scheduleBackgroundSync()
  }, SYNC_THROTTLE_MS)
}

/** Test-only: stop and clear the interval so a timer started in one test never
 *  leaks across a module reset. */
export function __stopTaskBackgroundSyncForTest(): void {
  if (syncTimer) {
    clearInterval(syncTimer)
    syncTimer = null
  }
}
