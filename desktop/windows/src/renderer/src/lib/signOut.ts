// User-initiated Sign Out. signOutUser wipes the local store, so recordings that
// exist only on this computer are uploaded first, and are deleted only after the user
// agrees. Separate from firebase.ts because the sync client imports that module.
import type { LocalConversation } from '../../../shared/types'
import { signOutUser } from './firebase'
import { recordingRecoveryEnabled, trackRecordingRecovery } from './recordingRecovery'
import { isAwaitingSync, syncLocalConversation } from './sync/conversationSync'

/** How long sign-out waits for pending uploads before asking. */
export const SIGN_OUT_UPLOAD_LIMIT_MS = 10_000
const IN_FLIGHT_POLL_MS = 250

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms))

/** A recording with content that has no cloud copy. Includes local-only rows (such as
 *  meeting transcripts), which never upload without the user asking. */
function isOnlyOnThisComputer(c: LocalConversation): boolean {
  return (
    (c.kind ?? 'recording') === 'recording' &&
    c.syncState !== 'done' &&
    (c.transcript.trim().length > 0 || (c.segments?.length ?? 0) > 0)
  )
}

async function uploadPending(deadline: number): Promise<number> {
  const pending = (await window.omi.listLocalConversations()).filter(isAwaitingSync)
  for (const c of pending) {
    while (Date.now() < deadline) {
      // null: this window is already uploading the row, so wait for that upload.
      const out = await syncLocalConversation(c).catch(() => undefined)
      if (out !== null) break
      await sleep(IN_FLIGHT_POLL_MS)
    }
  }
  return pending.length
}

/** Recordings the wipe would delete for good, or null when they cannot be read. */
async function onlyOnThisComputer(): Promise<string[] | null> {
  try {
    const rows = await window.omi.listLocalConversations()
    return rows.filter(isOnlyOnThisComputer).map((c) => c.id)
  } catch {
    return null
  }
}

/**
 * Sign out, saving pending recordings first. `confirmDelete` is asked only when
 * recordings would be lost (null = the count is unknown), and again if another one was
 * saved while it was open; false keeps the user signed in with everything in place.
 */
export async function requestSignOut(
  confirmDelete: (count: number | null) => Promise<boolean>
): Promise<void> {
  if (!recordingRecoveryEnabled()) return signOutUser()
  const uploaded = await Promise.race([
    uploadPending(Date.now() + SIGN_OUT_UPLOAD_LIMIT_MS).catch(() => 0),
    sleep(SIGN_OUT_UPLOAD_LIMIT_MS)
  ])
  try {
    let agreed: string[] | 'all' | undefined
    for (;;) {
      // What the user agrees to delete must not reach the cloud afterwards, so every
      // upload has ended before the count, and none starts until sign-out is over.
      await window.omi.pauseUploads()
      const left = await onlyOnThisComputer()
      if (!agreed && (left?.length !== 0 || uploaded)) {
        trackRecordingRecovery(
          {
            component: 'sync_dispatch',
            from: 'sign_out_wipe',
            to: left?.length === 0 ? 'cloud_upload' : 'ask_user',
            reason: 'sign_out',
            outcome: left?.length === 0 ? 'recovered' : 'degraded'
          },
          left === null ? {} : { left: left.length }
        )
      }
      if (agreed === 'all' || left?.every((id) => agreed?.includes(id))) break
      if (!(await confirmDelete(left?.length ?? null))) return
      agreed = left ?? 'all'
    }
    await signOutUser(agreed !== undefined)
  } finally {
    await window.omi.resumeUploads()
  }
}
