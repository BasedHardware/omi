// Conversation search: the server searches every cloud conversation, and rows that exist
// only on this computer are matched here.

import type { LocalConversation } from '../../../../shared/types'
import type { ConversationRow } from '../pageCache'
import type { SearchRequest } from '../omiApi.generated'
import { hideSyncedLocals } from '../sync/conversationsReconcile'
import { matchesQuery, type DateRange } from './filtering'

export const SEARCH_PAGE_SIZE = 50
/** macOS parity: typing is debounced before the search runs. */
export const SEARCH_DEBOUNCE_MS = 300

export function buildSearchRequest(
  query: string,
  dateRange: DateRange,
  page: number
): SearchRequest {
  return {
    query,
    page,
    per_page: SEARCH_PAGE_SIZE,
    include_discarded: false,
    ...(dateRange.start != null && { start_date: new Date(dateRange.start).toISOString() }),
    ...(dateRange.end != null && { end_date: new Date(dateRange.end).toISOString() })
  }
}

function localTextMatches(c: LocalConversation, query: string): boolean {
  const q = query.trim().toLowerCase()
  return (
    c.transcript.toLowerCase().includes(q) ||
    (c.messages ?? []).some((m) => m.content.toLowerCase().includes(q))
  )
}

/** Everything that matches `query`: the server's hits, rows already loaded (the search
 *  index can lag behind them) and local conversations by their whole text. A local copy
 *  is never listed next to its cloud conversation. */
export function searchRows(
  query: string,
  rows: ConversationRow[],
  hits: ConversationRow[],
  locals: LocalConversation[],
  localToRow: (c: LocalConversation) => ConversationRow
): ConversationRow[] {
  const loaded = new Map(rows.map((r) => [r.id, r]))
  const cloud = new Map(
    [...hits, ...rows].filter((r) => r.source === 'cloud').map((r) => [r.id, r])
  )
  const found = new Map<string, ConversationRow>()
  const add = (r: ConversationRow): void => void found.set(r.id, r)
  for (const r of rows) if (matchesQuery(r, query)) add(r)
  for (const r of hits) add(loaded.get(r.id) ?? r)
  for (const c of locals) {
    if (localTextMatches(c, query)) {
      const twin = c.syncState === 'done' && c.cloudId ? cloud.get(c.cloudId) : undefined
      add(twin ?? loaded.get(c.id) ?? localToRow(c))
    }
  }
  const visibleLocals = new Set(hideSyncedLocals(locals, new Set(cloud.keys())).map((c) => c.id))
  for (const c of locals) if (!visibleLocals.has(c.id)) found.delete(c.id)
  return [...found.values()].sort((a, b) => b.sortAt - a.sortAt)
}
