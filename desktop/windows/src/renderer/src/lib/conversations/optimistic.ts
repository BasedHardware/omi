// Pure row filtering and stale response checks for the Conversations list.

import type { ConversationRow } from '../pageCache'

/** Remove every row whose id is in `ids`. The merged list is always sorted
 *  sortAt-desc, so filtering preserves that order. Pure. */
export function removeRows(rows: ConversationRow[], ids: Iterable<string>): ConversationRow[] {
  const set = ids instanceof Set ? ids : new Set(ids)
  if (set.size === 0) return rows
  return rows.filter((r) => !set.has(r.id))
}

/** A load/poll response may commit its result only if it is still the newest one
 *  issued. A superseded (stale) response must never overwrite fresher state — this
 *  is the epoch guard that prevents a slow 0s refetch from clobbering a 2.5s one. */
export function shouldCommit(gen: number, latest: number): boolean {
  return gen === latest
}
