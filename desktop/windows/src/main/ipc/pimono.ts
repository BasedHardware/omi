// IPC surface for the pi-mono session relay. The renderer holds the only live
// Firebase session on Windows, so it pushes {token, desktopApiBase} here on
// sign-in and on every id-token refresh; main caches it for the pi-mono adapter
// to read at spawn (see codingAgent/piMonoSession.ts).
//
// SECURITY: the payload carries a live Firebase ID token. `configurePiMonoSession`
// validates the shape and never logs the token; this handler must never log the
// payload either.

import { ipcMain } from 'electron'
import { configurePiMonoSession, getPiMonoSession } from '../codingAgent/piMonoSession'
import {
  controlPlaneOwnerId,
  ensurePiMonoAdapterRegistered,
  hasKnownControlPlaneOwner,
  setControlPlaneOwner
} from '../agentKernel/controlPlane'
import { verifyFirebaseIdToken } from '../auth/firebaseIdToken'
import { decodeUidFromIdToken } from '../auth/omiAuth'
import { getAssistantSettingsOwner, setAssistantSettingsOwner } from './assistantSettingsOwner'

let sessionRelayEpoch = 0

/** Registers the `pimono:*` IPC handlers backing the session store. */
export function registerPiMonoHandlers(): void {
  ipcMain.handle('pimono:setSession', async (_e, session: unknown): Promise<void> => {
    const myEpoch = ++sessionRelayEpoch
    configurePiMonoSession(session)
    // Wire the control-plane owner to the signed-in user, HOST-DERIVED and
    // SIGNATURE-VERIFIED. The relayed payload carries no uid; we take it from the
    // `sub` of the Firebase ID token in the now-validated session — but ONLY after
    // verifying that token is a genuine, unexpired, Google-signed token for this
    // project (verifyFirebaseIdToken). A mere decode would trust an unsigned
    // `{user_id: <victim>}` a compromised renderer could forge, letting it read
    // another local account's kernel chat. The owner is what scopes every kernel
    // session/surface row (surfaceSession.ts) to the real account instead of the
    // shared DEFAULT_LOCAL_OWNER_ID constant.
    //
    // On ANY verification failure (bad sig, wrong alg, expired, wrong aud/iss,
    // cert-fetch failure) uid is null → setControlPlaneOwner falls back to the
    // default constant → the cold-start gate (hasKnownControlPlaneOwner) refuses
    // kernel chat + control tools. Fail closed, never fall back to the decode path.
    // On sign-out (session === null) it resets to default.
    const current = getPiMonoSession()
    if (!current) {
      setControlPlaneOwner(null)
      setAssistantSettingsOwner(null, { signedOut: true })
      return
    }
    const previousOwner = hasKnownControlPlaneOwner()
      ? controlPlaneOwnerId()
      : getAssistantSettingsOwner()
    // Preserve the already-verified owner during an in-flight same-account token
    // refresh (decoded sub is used ONLY to decide whether to keep existing
    // verified ownership during re-verify, never to grant or switch ownership).
    const candidateUid = decodeUidFromIdToken(current.token)
    const sameAccountRefresh = Boolean(
      previousOwner && candidateUid && candidateUid === previousOwner
    )
    if (!sameAccountRefresh) {
      setControlPlaneOwner(null)
      setAssistantSettingsOwner(null, { signedOut: Boolean(previousOwner) })
    }

    const uid = await verifyFirebaseIdToken(current.token)
    // Fence on relay epoch + active token/uid rather than session object
    // identity: ensureFreshPiMonoSession replaces the session wrapper object at
    // spawn without changing the signed-in account, and must not leave both
    // owners unset until the next hourly relay.
    const active = getPiMonoSession()
    if (myEpoch !== sessionRelayEpoch || !active) return
    const activeUid = decodeUidFromIdToken(active.token)
    const tokenMatches = active.token === current.token
    const sameAccountSpawnRefresh = uid !== null && activeUid !== '' && activeUid === uid
    if (!tokenMatches && !sameAccountSpawnRefresh) {
      const refreshedUid = await verifyFirebaseIdToken(active.token)
      if (myEpoch !== sessionRelayEpoch || getPiMonoSession()?.token !== active.token) return
      setControlPlaneOwner(refreshedUid)
      setAssistantSettingsOwner(refreshedUid)
      ensurePiMonoAdapterRegistered()
      return
    }
    setControlPlaneOwner(uid)
    setAssistantSettingsOwner(uid)
    // Register the managed-cloud pi-mono adapter into the kernel now that a
    // session may be present. Idempotent, and a no-op when signed out (returns
    // false), so the registry stays empty until a real Firebase session exists.
    // DARK: registration only — nothing routes chat to pi-mono until PR-E.
    ensurePiMonoAdapterRegistered()
  })
}
