import { omiApi } from './apiClient'
import { auth } from './firebase'
import { cache } from './memoriesCache'
import { getCacheUid } from './persistentCache'
import { fetchAllMemories } from './memoriesBulk'
import type { Memory } from '../hooks/useMemories'

// Provenance tag the (now-removed) app-index pipeline stamped on every "Uses
// <App>" memory it synthesized. App→memory synthesis was removed to match the
// macOS app, which keeps app data in the local knowledge graph and never as
// memories. This tag now exists only so the one-time purge below can find and
// delete the legacy memories earlier builds created.
export const APP_MEMORY_TAG = 'omi-app-index'

// Content prefix the pipeline used ("Uses <App>"). Retained because the
// onboarding brain-map model still references it to recognize app-derived
// memories; kept here so that (untouched) file keeps compiling.
export const APP_MEMORY_PREFIX = 'Uses '

// Pure: ids of memories created by the app-index pipeline, matched STRICTLY by
// provenance tag — so legitimate user memories, even ones that happen to start
// with "Uses …", are never deleted.
export function appMemoryIdsToDelete(memories: Memory[]): string[] {
  return memories.filter((m) => m.tags?.includes(APP_MEMORY_TAG)).map((m) => m.id)
}

// Finish the entire read and verify ownership before the first deletion.
// The interceptor rechecks the same session after token waits and on retries.
export async function purgeAppMemories(): Promise<number> {
  const owner = auth.currentUser
  const uid = owner?.uid
  const { generation } = cache
  const sameOwner = (): boolean =>
    cache.generation === generation && !!uid && auth.currentUser === owner && getCacheUid() === uid
  if (!sameOwner()) throw new Error('App memory cleanup requires a signed-in owner')
  const all = await fetchAllMemories({ requireComplete: true })
  if (!sameOwner() || all.some((memory) => memory.uid !== uid))
    throw new Error('App memory cleanup owner changed')
  const ids = appMemoryIdsToDelete(all)
  for (const id of ids) {
    if (!sameOwner()) throw new Error('App memory cleanup owner changed')
    await omiApi.delete(`/v3/memories/${encodeURIComponent(id)}`, {
      __canSend: sameOwner
    } as object)
  }
  return ids.length
}

const PURGE_FLAG = 'omi.appMemories.purged'

// Run purgeAppMemories at most once per install. The flag is set only after a
// clean pass, so an unauthenticated early run retries on the next launch.
// Best-effort: never throws, never blocks startup.
export async function purgeAppMemoriesOnce(): Promise<void> {
  try {
    if (localStorage.getItem(PURGE_FLAG)) return
    const owner = auth.currentUser
    if (!owner?.uid || owner.uid !== getCacheUid()) return
    const { generation } = cache
    await purgeAppMemories()
    if (
      cache.generation === generation &&
      auth.currentUser === owner &&
      owner.uid === getCacheUid()
    )
      localStorage.setItem(PURGE_FLAG, '1')
  } catch (e) {
    console.warn('[appIndex] one-time app-memory purge failed; will retry next launch', e)
  }
}

// Deprecated no-op. App→memory synthesis was removed for macOS parity; apps now
// reach the knowledge graph only via the local KG build (deriveAppNodes from the
// file index). Kept exported so the onboarding step that still calls it compiles
// untouched — onboarding's KG wiring is handled separately. Always returns 0.
export async function runAppIndexing(): Promise<number> {
  return 0
}
