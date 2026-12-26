import { omiApi } from './apiClient'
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
  /** Route used by the explicit history reader when the caller needs ledger rows. */
  path?: '/v3/memories' | '/v3/memories/ledger-history'
  /** Stop paging once this memory has been seen (the server has no route for a single one). */
  untilId?: string
  /** Asked before every page and every retry: false keeps the request from going out. */
  canSend?: () => boolean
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

export function nextMemoryCursor(response: MemoriesResponse): string | undefined {
  return headerValue(response.headers, MEMORY_NEXT_CURSOR_HEADER)
}

export function listTruncatedFromResponse(response: MemoriesResponse): boolean {
  return headerValue(response.headers, MEMORY_LIST_TRUNCATED_HEADER)?.toLowerCase() === 'true'
}

// Page through every memory. GET /v3/memories clamps `limit` to at most 500
// (no first-page 5000 expansion — that caused prod GET 504s). Request the
// server max page on every call and advance `offset` by items actually received.
// Dedupes by id; stops on empty page or zero new ids; throws when the final
// response was cut short by the server's read budget (X-Omi-List-Truncated).
const MEMORIES_PAGE_LIMIT = 500
const MAX_MEMORY_PAGES = 10_000
//
// `onResponse` fires for every raw page response so a caller (the Memories page)
// can read capability headers off the first page without a second request.
// It is the single source of truth for "fetch every
// memory": the display hook (useMemories) and the bulk export/purge paths all go
// through it, so the pagination contract can never drift between them again.
export async function fetchAllMemoriesPaged(
  onResponse?: (res: MemoriesResponse) => void,
  options: FetchMemoriesOptions = {}
): Promise<Memory[]> {
  const byId = new Map<string, Memory>()
  const path = options.path ?? '/v3/memories'
  let offset = 0
  let cursor: string | undefined
  let pageCount = 0
  while (pageCount < MAX_MEMORY_PAGES) {
    const params: Record<string, string | number> = { limit: MEMORIES_PAGE_LIMIT }
    if (cursor) params.cursor = cursor
    else params.offset = offset
    const config = options.canSend ? { params, __canSend: options.canSend } : { params }
    const r = await omiApi.get(path, config as object)
    onResponse?.(r)
    const nextCursor = nextMemoryCursor(r)
    const lastTruncated = listTruncatedFromResponse(r)
    const page = (Array.isArray(r.data) ? r.data : (r.data?.memories ?? [])) as Memory[]
    pageCount++
    let added = 0
    for (const m of page) {
      if (m.id && !byId.has(m.id)) {
        byId.set(m.id, m)
        added++
      }
    }
    if (options.untilId && byId.has(options.untilId)) break
    // A server-side filter may yield an empty physical page while the cursor
    // advances, so keep following an explicit continuation cursor.
    if (nextCursor) {
      if (nextCursor === cursor) {
        // An unchanged cursor means the server cannot continue (budget spent);
        // with the truncated flag set that must not masquerade as a complete list.
        if (lastTruncated) throw new Error(MEMORY_TRUNCATED_MESSAGE)
        break
      }
      cursor = nextCursor
      continue
    }
    if (page.length === 0 || added === 0) {
      // Only the LAST response's flag matters: in offset mode a truncated page
      // still advances by rows received, so a later complete page recovers and
      // the final empty page ends the walk cleanly.
      if (lastTruncated) throw new Error(MEMORY_TRUNCATED_MESSAGE)
      break
    }
    offset += page.length
  }
  if (pageCount >= MAX_MEMORY_PAGES) {
    throw new Error(
      'Memory pagination exceeded the client safety bound; resume with a server cursor'
    )
  }
  return [...byId.values()]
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
// collaterally 429 unrelated chat/sync/goals calls for the same user. `canSend` is asked before
// every chunk and retry: once it is false, the rest is neither sent nor counted.
export async function postMemoriesBatched(
  contents: string[],
  canSend: () => boolean
): Promise<BatchImportTally> {
  let ok = 0
  let failed = 0
  let firstError: string | undefined
  for (let i = 0; i < contents.length; i += MEMORIES_IMPORT_BATCH_SIZE) {
    if (!canSend()) break
    const chunk = contents.slice(i, i + MEMORIES_IMPORT_BATCH_SIZE)
    try {
      const body = { memories: chunk.map((content) => ({ content })) }
      const r = await omiApi.post('/v3/memories/batch', body, { __canSend: canSend } as object)
      ok += r.data?.created_count ?? chunk.length
    } catch (e) {
      if ((e as { notSent?: boolean }).notSent && !canSend()) break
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

// `unclear`: a delete was sent, but no answer says whether it worked.
export type DeleteOutcome = 'deleted' | 'failed' | 'changed' | 'unclear'
export type BulkDeleteTally = Record<DeleteOutcome, number>
export type PickedMemory = Pick<Memory, 'id' | 'content'>

// Delete the memories the person picked, one at a time, ~1.1s apart, waiting out 429s
// (honoring Retry-After). Right before each delete, also after a 429, the memory is looked
// up again: if it no longer reads the way the person saw it, or is gone, it is left alone
// and counted as `changed`. If it cannot be looked up, the run ends there. Nothing but a 429
// is tried again: only that answer proves that the delete did not happen. `onResult` fires
// after each memory, with its present version when it stays. `shouldStop` is rechecked after
// every wait and lookup. A memory reached by neither fires no `onResult`: it still exists.
export async function deleteMemoriesPaced(
  picked: PickedMemory[],
  onResult: (id: string, outcome: DeleteOutcome, tally: BulkDeleteTally, now?: Memory) => void,
  shouldStop?: () => boolean
): Promise<BulkDeleteTally & { firstError?: string }> {
  const tally: BulkDeleteTally = { deleted: 0, failed: 0, changed: 0, unclear: 0 }
  let firstError: string | undefined
  const canSend = (): boolean => !shouldStop?.()
  for (let i = 0; i < picked.length; i++) {
    const { id, content } = picked[i]
    let outcome: DeleteOutcome | undefined
    let now: Memory | undefined
    for (let attempt = 0; attempt < 30 && !outcome; attempt++) {
      if (shouldStop?.()) return { ...tally, firstError }
      try {
        now = (await fetchAllMemories({ untilId: id, canSend })).find((m) => m.id === id)
      } catch (e) {
        if (!shouldStop?.()) firstError ??= (e as Error).message
        return { ...tally, firstError }
      }
      if (shouldStop?.()) return { ...tally, firstError }
      if (!now || now.content !== content) {
        outcome = 'changed'
        break
      }
      try {
        // __noRetry: this loop owns the retries, so none is sent without a new lookup.
        // __canSend: a stop while the request still waits for its token keeps it from going out.
        const options = { __noRetry: true, __canSend: canSend }
        await omiApi.delete(`/v3/memories/${id}`, options as object)
        outcome = 'deleted'
      } catch (e) {
        const { response, notSent, message } = e as Error & {
          response?: { status?: number; headers?: Record<string, string> }
          notSent?: boolean
        }
        const status = response?.status
        if (notSent && shouldStop?.()) return { ...tally, firstError }
        if (status === 404) {
          outcome = 'changed' // somebody else deleted it since the lookup
          now = undefined
        } else if (status === 429) {
          const ra = Number(response?.headers?.['retry-after'])
          await waitInterruptible(
            Number.isFinite(ra) && ra > 0 ? ra * 1000 : Math.min(3000 * 1.6 ** attempt, 60_000),
            shouldStop
          )
        } else {
          firstError ??= status ? `HTTP ${status}` : message
          outcome = notSent || (status && status < 500) ? 'failed' : 'unclear'
        }
      }
    }
    if (!outcome) {
      firstError ??= 'HTTP 429'
      outcome = 'failed'
    }
    tally[outcome]++
    onResult(id, outcome, { ...tally }, now)
    // Only pace before the *next* request. After the last id there is nothing
    // left to space out, so serving this wait would just delay the caller
    // (e.g. Memories.tsx's setDeleting(false) / completion toast) by ~1.1s.
    if (i < picked.length - 1) {
      await waitInterruptible(1100, shouldStop) // space out consecutive deletes; Stop skips the wait
    }
  }
  return { ...tally, firstError }
}
