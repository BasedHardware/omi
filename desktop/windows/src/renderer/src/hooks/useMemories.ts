import { useEffect, useState } from 'react'
import { omiApi } from '../lib/apiClient'
import {
  canonicalLifecycleFromResponse,
  deleteMemoriesPaced,
  fetchAllMemoriesPaged,
  type DeleteOutcome,
  type MemoriesResponse,
  type PickedMemory
} from '../lib/memoriesBulk'
import {
  cache,
  hydrateFromDisk,
  publish,
  subscribers,
} from '../lib/memoriesCache'
import { captureSession, mountedOwner } from '../lib/ownerGuard'
import { getCacheUid } from '../lib/persistentCache'
import {
  parseKnowledgeLedgerMemory,
  type KnowledgeLedgerMemory
} from '../../../shared/knowledgeLedger'

/** Memory is the legacy adapter plus optional knowledge_ledger.v1 fields. */
export type Memory = KnowledgeLedgerMemory

// Optional extra fields for a created memory. `tags` carries provenance (e.g.
// 'omi-app-index'); `category` is sent best-effort — the server may ignore or
// reassign it, so UI coloring must not depend on it.
export type CreateMemoryExtra = { category?: string; tags?: string[] }

// Fetch EVERY memory for the page via the shared pager (server page cap 500).
// Read the existing device-scope capability (paired with lifecycle); sort
// newest-first because the server does not guarantee created_at order.
// `sameOwner` is asked before every page and retry, so none is read as the next account.
async function fetchMemories(sameOwner: () => boolean): Promise<Memory[]> {
  const onResponse = (r: MemoriesResponse): void => {
    const lifecycleExposed = canonicalLifecycleFromResponse(r)
    if (lifecycleExposed !== null && sameOwner()) cache.canonicalLifecycleExposed = lifecycleExposed
  }
  const list = await fetchAllMemoriesPaged(onResponse, { canSend: sameOwner })
  return list
    .map(parseKnowledgeLedgerMemory)
    .filter((memory): memory is Memory => memory !== null)
    .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
}

// Shared by editMemory and setMemoryVisibility: both PATCH a single field and
// send it as a QUERY param, not a JSON body — that's the backend's actual
// contract for PATCH /v3/memories/{id}[/visibility] (see edit_memory /
// update_memory_visibility in backend/routers/memories.py, plain `value: str`
// function args, which FastAPI binds as query params for non-model types).
// Optimistic; reverts the cache on failure so the UI doesn't show a save that
// didn't happen.
async function patchMemoryOptimistic(
  id: string,
  urlPath: string,
  value: string,
  apply: (m: Memory) => Memory
): Promise<void> {
  const originUid = getCacheUid()
  const prev = cache.list ?? []
  publish(prev.map((m) => (m.id === id ? apply(m) : m)))
  try {
    await omiApi.patch(urlPath, null, { params: { value } })
  } catch (e) {
    // Revert only if still the same account — a switch mid-request already reset
    // A's cache, so re-publishing A's `prev` list would stamp it under B.
    if (getCacheUid() === originUid) publish(prev)
    throw e
  }
}

export function useMemories(): {
  memories: Memory[]
  loading: boolean
  error: string | null
  // True when the existing device-scope capability establishes lifecycle.
  // Gates the layer filter, including for empty accounts.
  canonicalLifecycleExposed: boolean
  createMemory: (content: string, extra?: CreateMemoryExtra) => Promise<void>
  editMemory: (id: string, content: string) => Promise<void>
  setMemoryVisibility: (id: string, visibility: 'public' | 'private') => Promise<void>
  deleteMemory: (
    memory: PickedMemory,
    sameOwner: () => boolean
  ) => Promise<{ outcome?: DeleteOutcome; reason?: string }>
  refresh: (sameOwner?: () => boolean) => Promise<void>
} {
  hydrateFromDisk()
  const [memories, setMemories] = useState<Memory[]>(cache.list ?? [])
  // Show cached memories immediately on cold start (no spinner) whenever we have a
  // snapshot to render — from disk (hydrateFromDisk) or a prior in-session fetch.
  // Only fall back to the loading state when there is genuinely nothing to show.
  // The revalidating fetch still runs (gated on cache.loaded), so fresh data lands
  // shortly after.
  const [loading, setLoading] = useState(!cache.loaded && (cache.list?.length ?? 0) === 0)
  const [error, setError] = useState<string | null>(cache.error)

  useEffect(() => {
    subscribers.add(setMemories)
    return () => {
      subscribers.delete(setMemories)
    }
  }, [])

  useEffect(() => {
    if (cache.loaded) return

    let cancelled = false
    const originUid = getCacheUid()
    const sameOwner = mountedOwner()
    ;(async () => {
      try {
        const list = await fetchMemories(sameOwner)
        // Account-switch guard (belt-and-suspenders alongside `cancelled`): drop the
        // publish if the account changed while the fetch was in flight, so it can't
        // write A's memories under B's uid on a future in-place switch.
        if (!cancelled && sameOwner() && getCacheUid() === originUid) {
          cache.error = null
          publish(list)
        }
      } catch (e) {
        if (!cancelled && sameOwner()) {
          const msg =
            (e as { response?: { data?: { detail?: string } }; message: string }).response?.data
              ?.detail ?? (e as Error).message
          cache.error = msg
          setError(msg)
        }
      } finally {
        if (!cancelled) {
          // Only mark the module cache "loaded" if this fetch still belongs to the
          // current account. Otherwise a stale fetch would leave loaded=true with
          // list=null (reset by teardown), so account B would skip its own
          // revalidation (if (cache.loaded) return) and show an empty list.
          if (sameOwner() && getCacheUid() === originUid) cache.loaded = true
          setLoading(false)
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [])

  // Create a manual memory, then re-fetch so the list reflects whatever the
  // server actually stored (id, timestamps, category) rather than guessing the
  // POST response shape.
  const createMemory = async (content: string, extra?: CreateMemoryExtra): Promise<void> => {
    const text = content.trim()
    if (!text) return
    const sameOwner = captureSession()
    const options = { __canSend: sameOwner }
    await omiApi.post('/v3/memories', { content: text, ...extra }, options as object)
    // It is saved. If only the reload fails, the list catches up on the next focus.
    await refresh(sameOwner).catch(() => {})
  }

  // Edit a memory's content.
  const editMemory = async (id: string, content: string): Promise<void> => {
    const text = content.trim()
    if (!text) return
    await patchMemoryOptimistic(id, `/v3/memories/${id}`, text, (m) => ({ ...m, content: text }))
  }

  // Same query-param contract as editMemory, for PATCH /v3/memories/{id}/visibility.
  const setMemoryVisibility = async (
    id: string,
    visibility: 'public' | 'private'
  ): Promise<void> => {
    await patchMemoryOptimistic(id, `/v3/memories/${id}/visibility`, visibility, (m) => ({
      ...m,
      visibility
    }))
  }

  // Delete a single memory, optimistically dropping it from the list. The Memories page
  // owns the undo window and only calls this once the countdown elapses. `memory` and
  // `sameOwner` come from the click: the same text has the same id in two accounts, and
  // the text may have been changed elsewhere since, so it is looked up again first.
  const deleteMemory = async (
    memory: PickedMemory,
    sameOwner: () => boolean
  ): Promise<{ outcome?: DeleteOutcome; reason?: string }> => {
    if (!sameOwner()) return {}
    const originUid = getCacheUid()
    const at = cache.list?.findIndex((m) => m.id === memory.id) ?? -1
    const row = cache.list?.[at]
    publish((cache.list ?? []).filter((m) => m.id !== memory.id))
    let outcome: DeleteOutcome | undefined
    const { firstError: reason } = await deleteMemoriesPaced(
      [memory],
      (_id, result) => (outcome = result),
      () => !sameOwner()
    )
    if (outcome === 'deleted') {
      // A reload during a rate-limit pause may have brought the row back meanwhile.
      if (sameOwner() && cache.list?.some((m) => m.id === memory.id))
        publish(cache.list.filter((m) => m.id !== memory.id))
      return { outcome }
    }
    // Not confirmed: show the row again, in the list as it is now, then ask the server.
    // Same account only — see patchMemoryOptimistic.
    const list = cache.list ?? []
    if (row && getCacheUid() === originUid && !list.some((m) => m.id === row.id))
      publish([...list.slice(0, at), row, ...list.slice(at)])
    if (outcome === 'changed' || outcome === 'unclear') await refresh(sameOwner).catch(() => {})
    return { outcome, reason }
  }

  // Re-pull the server list and broadcast to all mounts. Used after a bulk
  // import so the Memories page and export count reflect the new memories. Ends
  // quietly when the account changes: no list is read or stored for another one.
  const refresh = async (sameOwner = captureSession()): Promise<void> => {
    if (!sameOwner()) return
    try {
      const list = await fetchMemories(sameOwner)
      if (sameOwner()) publish(list)
    } catch (e) {
      if (sameOwner()) throw e
    }
  }

  return {
    memories,
    loading,
    error,
    canonicalLifecycleExposed: cache.canonicalLifecycleExposed,
    createMemory,
    editMemory,
    setMemoryVisibility,
    deleteMemory,
    refresh
  }
}
