import { omiApi } from './apiClient'
import { auth } from './firebase'
import { cache } from './memoriesCache'
import { getCacheUid } from './persistentCache'
import type { Memory } from '../hooks/useMemories'

const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms))

// Sleep in short slices, returning as soon as shouldStop() flips. A single
// `await sleep(retryAfterMs)` is unobservable, so a Stop pressed during a pause
// cannot take effect until the whole wait has elapsed. Callers with no
// cancellation get the original single timer, unsliced.
const STOP_POLL_MS = 250
async function waitInterruptible(ms: number, shouldStop?: () => boolean): Promise<void> {
  if (!shouldStop) return sleep(ms)
  for (let waited = 0; waited < ms; waited += STOP_POLL_MS) {
    if (shouldStop()) return
    await sleep(Math.min(STOP_POLL_MS, ms - waited))
  }
}

// A raw axios response, narrowed to just what the pager's onResponse hook reads
// (headers) — avoids coupling this module to the full axios type surface.
export type MemoriesResponse = { data: unknown; headers?: Record<string, unknown> }

export type FetchMemoriesOptions = {
  /** Also require the full row shape needed to plan automatic cleanup. */
  requireComplete?: boolean
  /** Route used by the explicit history reader when the caller needs ledger rows. */
  path?: '/v3/memories' | '/v3/memories/ledger-history'
}

export const MEMORY_DEVICE_SCOPE_SUPPORTED_HEADER = 'x-omi-memory-device-scope-supported'
export const MEMORY_NEXT_CURSOR_HEADER = 'x-omi-memory-next-cursor'
export const MEMORY_LIST_TRUNCATED_HEADER = 'x-omi-list-truncated'
export const MEMORY_TRUNCATED_MESSAGE =
  'Memory list was truncated by the server read budget; result may be incomplete'

function headerValue(
  headers: Record<string, unknown> | undefined,
  name: string
): string | undefined {
  if (!headers) return undefined
  const wanted = name.toLowerCase()
  const entry = Object.entries(headers).find(([key]) => key.toLowerCase() === wanted)?.[1]
  return typeof entry === 'string' && entry.trim() ? entry.trim() : undefined
}

export function canonicalLifecycleFromResponse(response: MemoriesResponse): boolean | null {
  const value = headerValue(response.headers, MEMORY_DEVICE_SCOPE_SUPPORTED_HEADER)
  return value === undefined ? null : value === 'true'
}

function continuationHeader(response: MemoriesResponse, name: string): string | undefined {
  const values = Object.entries(response.headers ?? {}).filter(
    ([key]) => key.toLowerCase() === name
  )
  if (!values.length) return undefined
  const value = values[0][1]
  // Axios can coalesce repeated response headers into one comma-separated value.
  if (values.length !== 1 || typeof value !== 'string' || !/^[^,\s]+$/.test(value.trim()))
    throw new Error(MEMORY_TRUNCATED_MESSAGE)
  return value.trim()
}

export function nextMemoryCursor(response: MemoriesResponse): string | undefined {
  return continuationHeader(response, MEMORY_NEXT_CURSOR_HEADER)
}

// A malformed completeness flag cannot prove a page is complete.
function flagged(response: MemoriesResponse, name: string): boolean {
  return Object.entries(response.headers ?? {}).some(
    ([key, value]) =>
      key.toLowerCase() === name &&
      (typeof value !== 'string' || value.trim().toLowerCase() !== 'false')
  )
}

export function listTruncatedFromResponse(response: MemoriesResponse): boolean {
  return flagged(response, MEMORY_LIST_TRUNCATED_HEADER)
}

export function incompleteConversationPage(response: MemoriesResponse, limit: number): boolean {
  return (
    listTruncatedFromResponse(response) ||
    !Array.isArray(response.data) ||
    (response.data.length < limit &&
      (flagged(response, 'x-omi-has-more') || !!headerValue(response.headers, 'x-omi-next-cursor')))
  )
}

// Only servers without a cursor use the legacy offset walk. The two orderings
// can disagree for equal timestamps, so never switch modes partway through.
const MEMORIES_PAGE_LIMIT = 500
const MAX_MEMORY_PAGES = 10_000

// Sign-out resets the cache before Firebase signs out and keeps the last UID.
// A late response must not rehydrate that cache, even on a same-UID sign-in.
export function captureMemorySession(): () => boolean {
  const { generation } = cache
  const owner = auth.currentUser
  const uid = getCacheUid()
  return () =>
    cache.generation === generation &&
    auth.currentUser === owner &&
    getCacheUid() === uid &&
    (!uid || owner?.uid === uid)
}

export async function fetchAllMemoriesPaged(
  onResponse?: (res: MemoriesResponse) => void,
  options: FetchMemoriesOptions = {}
): Promise<Memory[]> {
  const uid = auth.currentUser?.uid
  const isCurrent = captureMemorySession()
  if (!uid?.trim() || !isCurrent()) throw new Error('Memory list requires a signed-in owner')
  const byId = new Map<string, Memory>()
  const path = options.path ?? '/v3/memories'
  let offset = 0
  let cursor: string | undefined
  const seenCursors = new Set<string>()
  for (let pageCount = 0; pageCount < MAX_MEMORY_PAGES; pageCount++) {
    const params: Record<string, string | number> = { limit: MEMORIES_PAGE_LIMIT }
    if (cursor) params.cursor = cursor
    else params.offset = offset
    const config = { params, __canSend: isCurrent }
    const r = await omiApi.get(path, config)
    if (!isCurrent()) throw new Error('Memory session changed')
    const nextCursor = nextMemoryCursor(r)
    const hasMore = continuationHeader(r, 'x-omi-has-more')?.toLowerCase()
    // Older readers also accepted a plain { memories: [...] } envelope. Never
    // discard unknown pagination metadata or accept an envelope for cleanup.
    const page = (
      !options.requireComplete &&
      Array.isArray(r.data?.memories) &&
      Object.keys(r.data).length === 1
        ? r.data.memories
        : r.data
    ) as Memory[]
    if (
      r.status !== 200 ||
      !Array.isArray(page) ||
      listTruncatedFromResponse(r) ||
      (hasMore !== undefined && hasMore !== String(!!nextCursor)) ||
      continuationHeader(r, 'x-omi-next-cursor') ||
      (nextCursor && (offset > 0 || seenCursors.has(nextCursor)))
    )
      throw new Error(MEMORY_TRUNCATED_MESSAGE)

    onResponse?.(r)
    for (const m of page) {
      if (typeof m?.id !== 'string' || !m.id.trim() || byId.has(m.id))
        throw new Error(MEMORY_TRUNCATED_MESSAGE)
      if (m.uid !== uid) throw new Error('Memory owner mismatch')
      if (
        options.requireComplete &&
        (m.is_locked !== false ||
          typeof m.created_at !== 'string' ||
          !Number.isFinite(Date.parse(m.created_at)) ||
          typeof m.updated_at !== 'string' ||
          !Number.isFinite(Date.parse(m.updated_at)) ||
          typeof m.content !== 'string' ||
          !m.content.trim() ||
          (m.tags != null &&
            (!Array.isArray(m.tags) || m.tags.some((tag) => typeof tag !== 'string'))))
      )
        throw new Error('Incomplete memory row during cleanup')
      byId.set(m.id, m)
    }
    // Filtered windows can be empty. Only the absence of a continuation
    // ends a cursor walk, even when the terminal page is full.
    if (nextCursor) {
      seenCursors.add(nextCursor)
      cursor = nextCursor
    } else if (cursor || page.length === 0) {
      return [...byId.values()]
    } else {
      offset += page.length
    }
  }
  throw new Error('Memory pagination exceeded the client safety bound; resume with a server cursor')
}

// Convenience wrapper for callers that only need the full list (export/purge).
export function fetchAllMemories(options?: FetchMemoriesOptions): Promise<Memory[]> {
  return fetchAllMemoriesPaged(undefined, options)
}

// Cap aligned with the backend's MEMORIES_BATCH_MAX (backend/routers/memories.py)
// so a chunk can never be rejected for exceeding the server's per-request limit.
export const MEMORIES_IMPORT_BATCH_SIZE = 100

export type BatchImportTally = { ok: number; failed: number; firstError?: string }

// Send memory contents through POST /v3/memories/batch in chunks of at most
// MEMORIES_IMPORT_BATCH_SIZE, one request per chunk, sequentially. Replaces the
// old one-POST-per-memory fan-out (up to hundreds of requests for a large
// import), which could blow through the per-Authorization rate limit and
// collaterally 429 unrelated chat/sync/goals calls for the same user.
export async function postMemoriesBatched(contents: string[]): Promise<BatchImportTally> {
  let ok = 0
  let failed = 0
  let firstError: string | undefined
  for (let i = 0; i < contents.length; i += MEMORIES_IMPORT_BATCH_SIZE) {
    const chunk = contents.slice(i, i + MEMORIES_IMPORT_BATCH_SIZE)
    try {
      const r = await omiApi.post('/v3/memories/batch', {
        memories: chunk.map((content) => ({ content }))
      })
      ok += r.data?.created_count ?? chunk.length
    } catch (e) {
      const msg =
        (e as { response?: { status?: number; data?: { detail?: string } }; message: string })
          .response?.data?.detail ??
        (e as { response?: { status?: number } }).response?.status?.toString() ??
        (e as Error).message
      if (!firstError) firstError = msg
      failed += chunk.length
    }
  }
  return { ok, failed, firstError }
}

export type BulkDeleteTally = { deleted: number; failed: number; firstError?: string }

// Delete memories by id, paced under the server's 60-per-hour delete cap: one at
// a time at ~1.1s, waiting out 429s (honoring Retry-After) and retrying the same
// id rather than failing. 404 = already gone (idempotent). `onResult` fires after
// each id so the UI can drop the row and show progress. `shouldStop` is
// rechecked after every wait, rate-limit pauses included. An id cancelled
// mid-retry counts as neither deleted nor failed and fires no `onResult`,
// because it still exists.
export async function deleteMemoriesPaced(
  ids: string[],
  onResult: (id: string, ok: boolean, tally: { deleted: number; failed: number }) => void,
  shouldStop?: () => boolean
): Promise<BulkDeleteTally> {
  let deleted = 0
  let failed = 0
  let firstError: string | undefined
  for (let i = 0; i < ids.length; i++) {
    const id = ids[i]
    if (shouldStop?.()) break
    let ok = false
    let stopped = false
    for (let attempt = 0; attempt < 30; attempt++) {
      try {
        // __noRetry: this loop owns 429 handling, so the axios interceptor's
        // short backoff doesn't fight the hourly rate window.
        await omiApi.delete(`/v3/memories/${id}`, {
          ...({
            __noRetry: true,
            __canSend: shouldStop ? () => !shouldStop() : undefined
          } as object)
        })
        ok = true
        break
      } catch (e) {
        const resp = (e as { response?: { status?: number; headers?: Record<string, string> } })
          .response
        const status = resp?.status
        if (status === 404) {
          ok = true // already gone
          break
        }
        if (status === 429) {
          const ra = Number(resp?.headers?.['retry-after'])
          await waitInterruptible(
            Number.isFinite(ra) && ra > 0 ? ra * 1000 : Math.min(3000 * 1.6 ** attempt, 60_000),
            shouldStop
          )
          // Without this recheck the pause ends and the retry deletes one more
          // memory after the user already asked to stop.
          if (shouldStop?.()) {
            stopped = true
            break
          }
          continue
        }
        if (!firstError) firstError = status ? `HTTP ${status}` : (e as Error).message
        break
      }
    }
    if (stopped) break // cancelled mid-retry: neither deleted nor failed
    if (ok) deleted++
    else failed++
    onResult(id, ok, { deleted, failed })
    // Only pace before the *next* request. After the last id there is nothing
    // left to space out, so serving this wait would just delay the caller
    // (e.g. Memories.tsx's setDeleting(false) / completion toast) by ~1.1s.
    if (i < ids.length - 1) {
      await waitInterruptible(1100, shouldStop) // space out consecutive deletes; Stop skips the wait
    }
  }
  return { deleted, failed, firstError }
}
