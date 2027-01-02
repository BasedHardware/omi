// Tells our server that the main window loaded with fallback auth storage. Must not import firebase
// or the API clients: firebase.ts calls it while `auth` is still being created, and they
// attach the account. The request is one word, so the server can only count it.
import { isSecondaryWindow } from './windowRole'

let sent = false

/** Sent each time the main window loads, from no other window. Never throws and is never retried. */
export function reportAuthStorageFallback(): void {
  try {
    if (sent || typeof window === 'undefined' || isSecondaryWindow()) return
    sent = true
    void fetch(`${import.meta.env.VITE_OMI_API_BASE}/v1/telemetry/auth-storage-starts`, {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain' },
      credentials: 'omit',
      body: navigator.userAgent.includes('Windows') ? 'windows' : 'other'
    }).catch(() => undefined)
  } catch {
    // Reporting must never affect sign-in.
  }
}
