import { useEffect, useState } from 'react'
import { omiApi } from '../lib/apiClient'
import { captureAuthRequestScope, getAuthSessionGeneration } from '../lib/authSessionScope'
import {
  canonicalLifecycleFromResponse,
  fetchAllMemoriesPaged,
  type MemoriesResponse
} from '../lib/memoriesBulk'
import { cache, hydrateFromDisk, publish, subscribers } from '../lib/memoriesCache'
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
async function fetchMemories(): Promise<Memory[]> {
  const originGeneration = getAuthSessionGeneration()
  const originUid = getCacheUid()
  const onResponse = (r: MemoriesResponse): void => {
    if (getAuthSessionGeneration() !== originGeneration || getCacheUid() !== originUid) return
    const lifecycleExposed = canonicalLifecycleFromResponse(r)
    if (lifecycleExposed !== null) cache.canonicalLifecycleExposed = lifecycleExposed
  }
  const list = await fetchAllMemoriesPaged(onResponse)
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
  apply: (m: Memory) => Memory,
  revertIfUnchanged: (current: Memory, original: Memory) => Memory
): Promise<Memory | null> {
  const originUid = getCacheUid()
  const originGeneration = getAuthSessionGeneration()
  const isCurrent = (): boolean =>
    getCacheUid() === originUid && getAuthSessionGeneration() === originGeneration
  const prev = cache.list ?? []
  const optimistic = prev.map((m) => (m.id === id ? apply(m) : m))
  const optimisticRow = optimistic.find((m) => m.id === id)
  publish(optimistic)
  try {
    const res = await omiApi.patch(
      urlPath,
      { value },
      { params: { value }, ...captureAuthRequestScope(originGeneration) }
    )
    if (!isCurrent()) throw new Error('Your sign-in changed. Please try again.')
    const status = (res as { data?: { status?: string } } | undefined)?.data?.status
    if (status !== undefined && status !== 'ok')
      throw new Error('The memory edit was not accepted. Please try again.')
    const rawReplacement = (res as { data?: { memory?: unknown } } | undefined)?.data?.memory
    const parsedReplacement = rawReplacement ? parseKnowledgeLedgerMemory(rawReplacement) : null
    if (rawReplacement && !parsedReplacement)
      throw new Error('The server returned an invalid memory edit.')
    if (parsedReplacement && isCurrent()) {
      const current = cache.list ?? []
      const seen = new Set<string>()
      const next = current
        .map((m) => (m.id === id || m.id === parsedReplacement.id ? parsedReplacement : m))
        .filter((m) => {
          if (seen.has(m.id)) return false
          seen.add(m.id)
          return true
        })
      publish(next)
    }
    return parsedReplacement
  } catch (e) {
    // Revert only if still the same account — a switch mid-request already reset
    // A's cache, so re-publishing A's `prev` list would stamp it under B.
    if (isCurrent()) {
      const original = prev.find((m) => m.id === id)
      if (original) {
        publish(
          (cache.list ?? []).map((m) => {
            if (m.id !== id) return m
            if (m === optimisticRow) return original
            return revertIfUnchanged(m, original)
          })
        )
      }
    }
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
  editMemory: (id: string, content: string) => Promise<Memory | null>
  setMemoryVisibility: (id: string, visibility: 'public' | 'private') => Promise<void>
  deleteMemory: (id: string) => Promise<void>
  refresh: () => Promise<void>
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
    const originGeneration = getAuthSessionGeneration()
    const isCurrent = (): boolean =>
      getCacheUid() === originUid && getAuthSessionGeneration() === originGeneration
    ;(async () => {
      try {
        const list = await fetchMemories()
        // Account-switch guard (belt-and-suspenders alongside `cancelled`): drop the
        // publish if the account changed while the fetch was in flight, so it can't
        // write A's memories under B's uid on a future in-place switch.
        if (!cancelled && isCurrent()) {
          cache.error = null
          publish(list)
        }
      } catch (e) {
        if (!cancelled && isCurrent()) {
          const msg =
            (e as { response?: { data?: { detail?: string } }; message: string }).response?.data
              ?.detail ?? (e as Error).message
          cache.error = msg
          setError(msg)
        }
      } finally {
        if (!cancelled && isCurrent()) {
          // Only mark the module cache "loaded" if this fetch still belongs to the
          // current account. Otherwise a stale fetch would leave loaded=true with
          // list=null (reset by teardown), so account B would skip its own
          // revalidation (if (cache.loaded) return) and show an empty list.
          cache.loaded = true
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
    const originUid = getCacheUid()
    const originGeneration = getAuthSessionGeneration()
    await omiApi.post(
      '/v3/memories',
      { content: text, ...extra },
      captureAuthRequestScope(originGeneration)
    )
    if (getCacheUid() !== originUid || getAuthSessionGeneration() !== originGeneration) return
    const list = await fetchMemories()
    // Drop the publish if the account switched while the request was in flight
    // (same guard as the revalidation effect) — never write A's memories under B.
    if (getCacheUid() === originUid && getAuthSessionGeneration() === originGeneration)
      publish(list)
  }

  // Edit a memory's content and return any canonical replacement record.
  const editMemory = async (id: string, content: string): Promise<Memory | null> => {
    const text = content.trim()
    if (!text) return null
    return await patchMemoryOptimistic(
      id,
      `/v3/memories/${id}`,
      text,
      (m) => ({
        ...m,
        content: text
      }),
      (current, original) =>
        current.content === text ? { ...current, content: original.content } : current
    )
  }

  // Same query-param contract as editMemory, for PATCH /v3/memories/{id}/visibility.
  const setMemoryVisibility = async (
    id: string,
    visibility: 'public' | 'private'
  ): Promise<void> => {
    await patchMemoryOptimistic(
      id,
      `/v3/memories/${id}/visibility`,
      visibility,
      (m) => ({
        ...m,
        visibility
      }),
      (current, original) =>
        current.visibility === visibility
          ? { ...current, visibility: original.visibility }
          : current
    )
  }

  // Delete a single memory, optimistically dropping it from the cache and
  // reverting on failure. The Memories page owns the undo window (it keeps the
  // row hidden locally and only calls this once the countdown elapses), so by
  // the time this fires the delete is committed — there's no server call to
  // walk back, only the local list to restore if the request errors.
  const deleteMemory = async (id: string): Promise<void> => {
    const originUid = getCacheUid()
    const originGeneration = getAuthSessionGeneration()
    const prev = cache.list ?? []
    publish(prev.filter((m) => m.id !== id))
    try {
      await omiApi.delete(`/v3/memories/${id}`, captureAuthRequestScope(originGeneration))
    } catch (e) {
      // Same-account revert only — see patchMemoryOptimistic.
      if (getCacheUid() === originUid && getAuthSessionGeneration() === originGeneration)
        publish(prev)
      throw e
    }
  }

  // Re-pull the server list and broadcast to all mounts. Used after a bulk
  // import so the Memories page and export count reflect the new memories.
  const refresh = async (): Promise<void> => {
    const originUid = getCacheUid()
    const originGeneration = getAuthSessionGeneration()
    const list = await fetchMemories()
    if (getCacheUid() === originUid && getAuthSessionGeneration() === originGeneration)
      publish(list)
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
