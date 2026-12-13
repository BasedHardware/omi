// Pure owner-fence state for assistant-settings writes. Kept in an Electron-free
// leaf module so the signature-verified session relay can bind the active UID
// without pulling in Electron UI or notification dependencies at import time.
let currentOwnerUid: string | null = null
// Tracks whether ownership was explicitly revoked (sign-out or account switch
// in progress) vs. never verified yet (e.g. offline cert fetch / unset project
// id). When verification is unavailable (`currentOwnerUid === null` and not
// signedOut), signed-in tagged writes are not treated as stale so user toggles
// still persist locally.
let signedOut = false

/** Bind or clear the active authenticated owner UID for assistant-settings writes.
 *  An incoming `assistants:setSettings` patch carrying an old `ownerUid` /
 *  `expectedOwnerUid` is dropped after account replacement or explicit sign-out. */
export function setAssistantSettingsOwner(
  uid: string | null,
  options?: { signedOut?: boolean }
): void {
  const trimmed = typeof uid === 'string' ? uid.trim() : ''
  if (trimmed.length > 0) {
    currentOwnerUid = trimmed
    signedOut = false
    return
  }
  currentOwnerUid = null
  signedOut = options?.signedOut === true
}

export function getAssistantSettingsOwner(): string | null {
  return currentOwnerUid
}

export function isStaleOwnerWrite(patch: unknown, expectedOwnerUid?: unknown): boolean {
  const candidate =
    typeof expectedOwnerUid === 'string'
      ? expectedOwnerUid.trim()
      : patch &&
          typeof patch === 'object' &&
          typeof (patch as Record<string, unknown>).ownerUid === 'string'
        ? ((patch as Record<string, unknown>).ownerUid as string).trim()
        : null
  if (!candidate) return false
  if (currentOwnerUid === null) return signedOut
  return candidate !== currentOwnerUid
}
