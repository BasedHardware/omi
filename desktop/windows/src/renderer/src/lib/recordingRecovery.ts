import { trackEvent } from './analytics'
import { auth } from './firebase'
import { omiApi } from './apiClient'
import type { ClientFlagsResponse } from './omiApi.generated'

/** Kill switch in Omi's flag store (config/feature-flags.yaml). Unset, off or
 *  unreachable keeps recording recovery on: long recordings are compacted to the
 *  upload limit, sign-out saves pending recordings first, and always-on capture
 *  resumes after an outage. True restores the behaviour before SCA-10565. */
const killSwitchFlag = 'windows_recording_recovery_kill'
const REFRESH_MS = 30 * 60_000

let killedForUid: string | null = null
let refreshedUid: string | null = null
let refreshedAt = 0
let lastRefresh: Promise<void> = Promise.resolve()

/** Last known answer for the signed-in account. Never waits on the network. */
export function recordingRecoveryEnabled(): boolean {
  const uid = auth.currentUser?.uid
  return !uid || killedForUid !== uid
}

/** Refresh the switch, at most every 30 minutes per account. A failed fetch keeps
 *  the last answer and is retried on the next call. A call made while a fetch is
 *  running waits for that fetch. */
export function refreshRecordingRecovery(): Promise<void> {
  const uid = auth.currentUser?.uid
  if (!uid) return Promise.resolve()
  if (refreshedUid !== uid || Date.now() - refreshedAt >= REFRESH_MS) {
    refreshedUid = uid
    refreshedAt = Date.now()
    lastRefresh = fetchKillSwitch(uid)
  }
  return lastRefresh
}

async function fetchKillSwitch(uid: string): Promise<void> {
  try {
    // __noRetry: a background read must never drive the re-auth flow.
    const config = { params: { surface: 'windows' }, __noRetry: true }
    const { data } = await omiApi.get<ClientFlagsResponse>('/v1/flags', config)
    if (auth.currentUser?.uid !== uid) return
    const killed = data.flags.some((f) => f.key === killSwitchFlag && f.enabled)
    killedForUid = killed ? uid : null
  } catch {
    if (refreshedUid === uid) refreshedAt = 0
  }
}

type RecoveryStep = {
  component: 'sync_dispatch' | 'stt_live_session'
  from: string
  to: string
  reason: 'segment_limit' | 'sign_out' | 'reconnect_exhausted'
  outcome: 'recovered' | 'degraded' | 'exhausted'
}

export function trackRecordingRecovery(
  step: RecoveryStep,
  extra: Record<string, number> = {}
): void {
  trackEvent('fallback_triggered', { ...step, ...extra })
}
