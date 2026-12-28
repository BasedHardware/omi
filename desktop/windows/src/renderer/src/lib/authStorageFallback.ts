// Reports that this start uses fallback auth storage. Must not import firebase or
// analytics: firebase.ts calls it while `auth` is still being created, and analytics
// attaches the account's uid. The event carries no account, device, reason or path.
import { POSTHOG_HOST, POSTHOG_KEY } from './posthogTarget'
import { isSecondaryWindow } from './windowRole'

let sent = false

/** Once per start, from the main window only. Never throws. */
export function reportAuthStorageFallback(): void {
  try {
    if (sent || typeof window === 'undefined' || isSecondaryWindow()) return
    sent = true
    void fetch(`${POSTHOG_HOST}/i/v0/e/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        api_key: POSTHOG_KEY,
        event: 'Windows Auth Storage Fallback',
        // PostHog requires a value and samples by it. Random, used once, never stored.
        distinct_id: crypto.randomUUID(),
        properties: {
          platform: navigator.userAgent.includes('Windows') ? 'windows' : 'other',
          $process_person_profile: false,
          $geoip_disable: true,
          $ip: null
        }
      })
    }).catch(() => undefined)
  } catch {
    // Reporting must never affect sign-in.
  }
}
