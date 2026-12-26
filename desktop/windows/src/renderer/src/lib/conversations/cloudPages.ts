// Reading the cloud conversation list one page at a time.

import { buildConversationQuery, type DateRange, type FolderFilter } from './filtering'

/** Page size of the cloud conversation list request. Over 50 the server answers 503 to a
 *  page it had to cut short, so without its page headers a short page is still the end. */
export const CONVERSATION_PAGE_SIZE = 100
/** With the headers readable, a smaller page gets past a long run of hidden rows. */
const HEADER_PAGE_SIZE = 50
/** Rows read again at the start of every older page. Finding one of them proves that
 *  nothing moved out of reach since the previous page (a delete shifts later rows up). */
const OVERLAP = 10
const MAX_STEPS_BACK = 3

/** Where the next older page starts. */
export type NextPage = {
  offset: number
  limit: number
  /** The page before had rows, so the overlap must contain one we know. */
  overlaps: boolean
}
type Row = { id: string }
type Query = Record<string, string | number | boolean>
export type FetchPage = (query: Query) => Promise<{ data: unknown; headers?: unknown }>
/** `next` is null at the end of the list. */
export type CloudPage<T> = { rows: T[]; next: NextPage | null }

async function readPage<T extends Row>(
  fetchPage: FetchPage,
  folder: FolderFilter,
  dateRange: DateRange,
  offset: number,
  limit: number
): Promise<CloudPage<T>> {
  const r = await fetchPage(buildConversationQuery(folder, dateRange, limit, offset))
  if (!Array.isArray(r.data)) throw new Error('Invalid conversation list')
  const rows = r.data as T[]
  const headers = (r.headers ?? {}) as Record<string, string | undefined>
  const hasMoreHeader = headers['x-omi-has-more']
  const truncated = headers['x-omi-list-truncated'] === 'true'
  // Storage rows read, hidden ones included. Without it, counting the visible rows can
  // only start the next page too early, never too late.
  const advance = Number(headers['x-omi-conversation-page-size'] ?? rows.length)
  const hasMore =
    truncated || (hasMoreHeader === undefined ? rows.length >= limit : hasMoreHeader === 'true')
  if (!hasMore) return { rows, next: null }
  if (!(advance > 0)) throw new Error('The conversation list was cut short')
  return {
    rows,
    next: {
      offset: offset + advance,
      limit: hasMoreHeader === undefined ? CONVERSATION_PAGE_SIZE : HEADER_PAGE_SIZE,
      overlaps: rows.length > 0
    }
  }
}

export function fetchFirstPage<T extends Row>(
  fetchPage: FetchPage,
  folder: FolderFilter,
  dateRange: DateRange
): Promise<CloudPage<T>> {
  return readPage(fetchPage, folder, dateRange, 0, CONVERSATION_PAGE_SIZE)
}

/** The page at `at`, plus any rows that moved up past it since the page before. */
export async function fetchOlderPage<T extends Row>(
  fetchPage: FetchPage,
  folder: FolderFilter,
  dateRange: DateRange,
  at: NextPage,
  isKnown: (id: string) => boolean
): Promise<CloudPage<T>> {
  let offset = at.overlaps ? Math.max(0, at.offset - OVERLAP) : at.offset
  const page = await readPage<T>(fetchPage, folder, dateRange, offset, at.limit)
  const byId = new Map(page.rows.map((r) => [r.id, r]))
  let earlier = page.rows
  for (let step = 0; at.overlaps && offset > 0 && step < MAX_STEPS_BACK; step++) {
    if (earlier.some((r) => isKnown(r.id))) break
    offset = Math.max(0, offset - at.limit)
    earlier = (await readPage<T>(fetchPage, folder, dateRange, offset, at.limit)).rows
    for (const r of earlier) if (!byId.has(r.id)) byId.set(r.id, r)
  }
  return { rows: [...byId.values()], next: page.next }
}

/** Add a page to the rows already loaded. A row on both sides is taken from the page. */
export function appendPage<T extends Row>(loaded: T[], page: T[]): T[] {
  const fresh = new Set(page.map((r) => r.id))
  return [...loaded.filter((r) => !fresh.has(r.id)), ...page]
}

/** Put a re-read first page on top of the older rows already loaded. Older rows are kept
 *  only when the page reaches them; otherwise there is a gap and paging starts again. */
export function replaceFirstPage<T extends Row & { sortAt: number }>(
  loaded: T[],
  loadedNext: NextPage | null | undefined,
  first: CloudPage<T>
): CloudPage<T> {
  if (loadedNext === undefined || first.next === null) return first
  const fresh = new Set(first.rows.map((r) => r.id))
  if (!loaded.some((r) => fresh.has(r.id))) return first
  const oldest = Math.min(...first.rows.map((r) => r.sortAt))
  const older = loaded.filter((r) => !fresh.has(r.id) && r.sortAt <= oldest)
  if (older.length === 0) return first
  return { rows: [...first.rows, ...older], next: loadedNext }
}
