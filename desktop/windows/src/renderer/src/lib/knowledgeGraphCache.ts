// Module-singleton cache for the brain map, a leaf module so that authTeardown can reset it
// without an import cycle (see memoriesCache.ts). useKnowledgeGraph.ts owns the requests.
import type { KnowledgeGraph } from '../../../shared/types'

export const cache = {
  graph: null as KnowledgeGraph | null,
  error: null as string | null,
  loaded: false
}

export function resetKnowledgeGraphCache(): void {
  cache.graph = null
  cache.error = null
  cache.loaded = false
}
