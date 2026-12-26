// Module-singleton cache for the Tasks page, a leaf module so that authTeardown can reset it
// without an import cycle (see memoriesCache.ts). Reads are already local-first-instant
// (SQLite via IPC); the cache just avoids a skeleton flash on revisit. `onTasksChanged` keeps
// it fresh, so there is no optimistic mirror here: main owns optimism + revert-on-failure.
import type { ActionItemRecord } from '../../../shared/types'

export type ConvMeta = { title: string; emoji?: string }

export const cache = {
  items: null as ActionItemRecord[] | null,
  convs: {} as Record<string, ConvMeta>,
  loaded: false
}

export function resetTasksCache(): void {
  cache.items = null
  cache.convs = {}
  cache.loaded = false
}
