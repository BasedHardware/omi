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
  resetMemoriesCache,
  subscribers,
} from '../lib/memoriesCache'
import { auth } from '../lib/firebase'
import { whenAccountReady } from '../lib/authTeardown'
import { captureSession, onAccountChange } from '../lib/ownerGuard'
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
  sameOwner: () => boolean,
  apply: (m: Memory) => Memory
): Promise<void> {
  if (!sameOwner()) throw new Error('Request owner changed')
  const prev = cache.list ?? []
  const options = { params: { value }, __canSend: sameOwner }
  publish(prev.map((m) => (m.id === id ? apply(m) : m)))
  try {
    await omiApi.patch(urlPath, null, options as object)
  } catch (e) {
    // Revert only in the same session: a sign-out or a switch has already cleared the
    // list, and the stored uid still names the account that left.
    if (sameOwner()) publish(prev)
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
  // `sameOwner` comes from the moment the draft or the memory was opened (captureSession).
  createMemory: (
    content: string,
    extra: CreateMemoryExtra | undefined,
    sameOwner: () => boolean
  ) => Promise<void>
  editMemory: (id: string, content: string, sameOwner: () => boolean) => Promise<void>
  setMemoryVisibility: (
    id: string,
    visibility: 'public' | 'private',
    sameOwner: () => boolean
  ) => Promise<void>
  deleteMemory: (
    memory: PickedMemory,
    sameOwner: () => boolean
  ) => Promise<{ outcome?: DeleteOutcome; reason?: string }>
  refresh: (sameOwner?: () => boolean) => Promise<void>
} {
  // While this device is still being switched to the account, the stored and the cached list
  // are those of the last one.
  const [ready] = useState(() => captureSession()())
  if (ready) hydrateFromDisk()
  const [memories, setMemories] = useState<Memory[]>(ready ? (cache.list ?? []) : [])
  // Show cached memories immediately on cold start (no spinner) whenever we have a
  // snapshot to render — from disk (hydrateFromDisk) or a prior in-session fetch.
  // Only fall back to the loading state when there is genuinely nothing to show.
  // The revalidating fetch still runs (gated on cache.loaded), so fresh data lands
  // shortly after.
  const [loading, setLoading] = useState(!ready || (!cache.loaded && !cache.list?.length))
  const [error, setError] = useState<string | null>(cache.error)

  useEffect(() => {
    subscribers.add(setMemories)
    return () => {
      subscribers.delete(setMemories)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    const load = async (): Promise<void> => {
      const uid = auth.currentUser?.uid
      if (!uid) return
      // Until this device is ready for the account, a list would be stored under the last one.
      await whenAccountReady(uid)
      const sameOwner = captureSession()
      if (cancelled || !sameOwner()) return
      try {
        if (cache.loaded) {
          setMemories(cache.list ?? [])
          setError(cache.error)
          return
        }
        const list = await fetchMemories(sameOwner)
        if (cancelled || !sameOwner()) return
        cache.error = null
        setError(null)
        publish(list)
      } catch (e) {
        if (cancelled || !sameOwner()) return
        const msg =
          (e as { response?: { data?: { detail?: string } }; message: string }).response?.data
            ?.detail ?? (e as Error).message
        cache.error = msg
        setError(msg)
      } finally {
        // Only for the account it was read for: the next one loads its own list.
        if (!cancelled && sameOwner()) {
          cache.loaded = true
          setLoading(false)
        }
      }
    }
    void load()
    // What is on screen belongs to the account that left. It goes at once, not after the wipe.
    const off = onAccountChange(() => {
      resetMemoriesCache()
      setError(null)
      setLoading(true)
      void load()
    })
    return () => {
      cancelled = true
      off()
    }
  }, [])

  // Create a manual memory, then re-fetch so the list reflects whatever the
  // server actually stored (id, timestamps, category) rather than guessing the
  // POST response shape.
  const createMemory = async (
    content: string,
    extra: CreateMemoryExtra | undefined,
    sameOwner: () => boolean
  ): Promise<void> => {
    const text = content.trim()
    if (!text) return
    const options = { __canSend: sameOwner }
    await omiApi.post('/v3/memories', { content: text, ...extra }, options as object)
    // It is saved. If only the reload fails, the list catches up on the next focus.
    await refresh(sameOwner).catch(() => {})
  }

  // Edit a memory's content.
  const editMemory = async (
    id: string,
    content: string,
    sameOwner: () => boolean
  ): Promise<void> => {
    const text = content.trim()
    if (!text) return
    await patchMemoryOptimistic(id, `/v3/memories/${id}`, text, sameOwner, (m) => ({
      ...m,
      content: text
    }))
  }

  // Same query-param contract as editMemory, for PATCH /v3/memories/{id}/visibility.
  const setMemoryVisibility = async (
    id: string,
    visibility: 'public' | 'private',
    sameOwner: () => boolean
  ): Promise<void> => {
    const path = `/v3/memories/${id}/visibility`
    await patchMemoryOptimistic(id, path, visibility, sameOwner, (m) => ({ ...m, visibility }))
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
    // Same session only — see patchMemoryOptimistic.
    const list = cache.list ?? []
    if (row && sameOwner() && !list.some((m) => m.id === row.id))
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
