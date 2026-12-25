// X (Twitter) import — main process. The backend reads an account's public posts by
// name, so there is no X sign-in: the person types a name, confirms the account that
// was found, and the backend imports it.
//
// Auth: the renderer holds the Firebase token, so it passes { apiBase, token }
// with each call (same token-relay convention as aiUserProfile/insight).
import { net } from 'electron'
import type { XAccount, XConnectorSession, XStatus, XSyncResult } from '../../shared/types'

async function authedFetch<T>(
  session: XConnectorSession,
  path: string,
  method: 'GET' | 'POST'
): Promise<T> {
  const res = await net.fetch(`${session.apiBase}${path}`, {
    method,
    headers: { Authorization: `Bearer ${session.token}`, 'X-App-Platform': 'windows' }
  })
  if (!res.ok) throw new Error(`X ${path.split('?')[0]} → HTTP ${res.status}`)
  return (await res.json()) as T
}

export async function xStatus(session: XConnectorSession): Promise<XStatus> {
  const d = await authedFetch<{
    connected?: boolean
    handle?: string
    post_count?: number
    memory_count?: number
    syncing?: boolean
  }>(session, '/v1/x/connection-status', 'GET')
  return {
    // Accounts connected through the retired sign-in may have no name to read posts by.
    connected: !!d.connected && !!d.handle,
    handle: d.handle,
    postCount: d.post_count ?? 0,
    memoryCount: d.memory_count ?? 0,
    syncing: !!d.syncing
  }
}

/** The X account behind a typed name, or null when there is none. */
export async function xFindAccount(
  session: XConnectorSession,
  name: string
): Promise<XAccount | null> {
  const d = await authedFetch<{ name?: string; profile?: string; desc?: string }>(
    session,
    `/v1/personas/twitter/profile?handle=${encodeURIComponent(name)}`,
    'GET'
  )
  return d.profile ? { handle: d.profile, name: d.name || d.profile, bio: d.desc || '' } : null
}

/** Import public posts: from `handle` once confirmed, or from the saved account without one. */
export async function xSync(session: XConnectorSession, handle?: string): Promise<XSyncResult> {
  const query = handle ? `?handle=${encodeURIComponent(handle)}` : ''
  const d = await authedFetch<{
    success?: boolean
    new_posts?: number
    memories_created?: number
    error?: string
  }>(session, `/v1/x/sync${query}`, 'POST')
  return {
    success: !!d.success,
    newPosts: d.new_posts ?? 0,
    memoriesCreated: d.memories_created ?? 0,
    error: d.error
  }
}

export async function xDisconnect(session: XConnectorSession): Promise<void> {
  await authedFetch<{ success?: boolean }>(session, '/v1/x/disconnect', 'POST')
}
