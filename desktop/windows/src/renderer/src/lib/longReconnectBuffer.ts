import { auth } from './firebase'
import { omiApi } from './apiClient'
import type { ClientFlagsResponse } from './omiApi.generated'

/** Kill switch in Omi's flag store (config/feature-flags.yaml). Unset, off or
 *  unreachable keeps the long reconnect buffer on; true restores the 5s one. */
export const LONG_RECONNECT_BUFFER_KILL = 'desktop_long_reconnect_buffer_kill'
const REFRESH_MS = 30 * 60_000

let killedForUid: string | null = null
let refreshedUid: string | null = null
let refreshedAt = 0

/** Last known answer for the signed-in account. Never waits on the network: the
 *  buffer matters most when the network is down. */
export function longReconnectBufferEnabled(): boolean {
  const uid = auth.currentUser?.uid
  return !uid || killedForUid !== uid
}

/** Refresh the switch, at most every 30 minutes per account. A failed fetch keeps
 *  the last answer and is retried on the next call. */
export async function refreshLongReconnectBuffer(): Promise<void> {
  const uid = auth.currentUser?.uid
  if (!uid || (refreshedUid === uid && Date.now() - refreshedAt < REFRESH_MS)) return
  refreshedUid = uid
  refreshedAt = Date.now()
  try {
    // __noRetry: a background read must never drive the re-auth flow.
    const config = { params: { surface: 'windows' }, __noRetry: true }
    const { data } = await omiApi.get<ClientFlagsResponse>('/v1/flags', config)
    if (auth.currentUser?.uid !== uid) return
    const killed = data.flags.some((f) => f.key === LONG_RECONNECT_BUFFER_KILL && f.enabled)
    killedForUid = killed ? uid : null
  } catch {
    if (refreshedUid === uid) refreshedAt = 0
  }
}
