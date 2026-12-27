import type { ConversationRow } from '../pageCache'

/** Remove every row whose id is in `ids`. The merged list is always sorted
 *  sortAt-desc, so filtering preserves that order. Pure. */
export function removeRows(rows: ConversationRow[], ids: Iterable<string>): ConversationRow[] {
  const set = ids instanceof Set ? ids : new Set(ids)
  if (set.size === 0) return rows
  return rows.filter((r) => !set.has(r.id))
}

export type Merge = {
  uid: string | null
  sources: ConversationRow[]
  target?: string | null
  restored?: boolean
  checking?: boolean
  seen?: boolean
}

// Kept with the account's list, independent of the mounted page and its filters.
export const mergeStore = {
  pending: new Set<Merge>(),
  removed: new Set<string>(),
  mergedIds: new Set<string>(),
  listeners: new Set<(result?: ConversationRow) => void>()
}

export function clearMerges(): void {
  mergeStore.pending.clear()
  mergeStore.removed.clear()
  mergeStore.mergedIds.clear()
  mergeStore.listeners.forEach((sync) => sync())
}

/** A load/poll response may commit its result only if it is still the newest one
 *  issued. A superseded (stale) response must never overwrite fresher state — this
 *  is the epoch guard that prevents a slow 0s refetch from clobbering a 2.5s one. */
export function shouldCommit(gen: number, latest: number): boolean {
  return gen === latest
}
