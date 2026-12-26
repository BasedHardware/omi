import { app } from 'electron'
import { join } from 'path'
import { readFileSync, writeFileSync } from 'fs'
import type { RewindCaptureQuality, RewindSettings } from '../../shared/types'

// Rewind capture is ON by default — screen history is a core feature, so a fresh
// install (no settings file yet) starts capturing. Once the user changes a
// setting it is persisted and these defaults no longer apply. excludedApps holds
// only USER additions; the built-in screenshot-tool exclusions live in
// shared/rewindExclusions and are merged in at capture time.
const DEFAULTS: RewindSettings = {
  captureEnabled: true,
  intervalMs: 1000,
  retentionDays: 14,
  excludedApps: [],
  // 720p — the resolution the capture path was tuned at. Sharper tiers cost CPU
  // and disk continuously, so they are opt-in.
  captureQuality: 'standard'
}

const QUALITIES: RewindCaptureQuality[] = ['standard', 'high', 'max']

function file(): string {
  return join(app.getPath('userData'), 'rewind-settings.json')
}

// On a Wayland session, continuous capture would re-trigger the desktop portal's
// "Share screen?" prompt on every frame (Electron exposes no persisted-consent
// path), so a fresh install defaults capture OFF there. On-demand "what's on my
// screen" is unaffected, and the user can still enable continuous capture
// explicitly (one prompt per session). X11 sessions keep the default-on behavior.
export function defaultCaptureEnabled(): boolean {
  return process.env.XDG_SESSION_TYPE !== 'wayland'
}

// Coerce a partial/untrusted settings object into a fully-valid one.
function sanitize(raw: Partial<RewindSettings>): RewindSettings {
  const intervalMs =
    typeof raw.intervalMs === 'number' && Number.isFinite(raw.intervalMs) && raw.intervalMs > 0
      ? raw.intervalMs
      : DEFAULTS.intervalMs
  const retentionDays =
    typeof raw.retentionDays === 'number' &&
    Number.isFinite(raw.retentionDays) &&
    raw.retentionDays >= 1
      ? Math.floor(raw.retentionDays)
      : DEFAULTS.retentionDays
  const excludedApps = Array.isArray(raw.excludedApps)
    ? raw.excludedApps
        .filter((s): s is string => typeof s === 'string')
        .map((s) => s.trim())
        .filter(Boolean)
    : []
  return {
    // Default ON: only an explicit `false` disables capture.
    captureEnabled: raw.captureEnabled !== false,
    intervalMs,
    retentionDays,
    excludedApps,
    // An unknown tier (older settings file, hand-edited value) falls back to the
    // default rather than reaching the capture host as an undefined constraint.
    captureQuality: QUALITIES.includes(raw.captureQuality as RewindCaptureQuality)
      ? (raw.captureQuality as RewindCaptureQuality)
      : DEFAULTS.captureQuality
  }
}

// Read the persisted settings, defaulting to capture-on. Never throws — a
// missing/corrupt file yields the defaults.
export function getPersistedRewindSettings(): RewindSettings {
  try {
    return sanitize(JSON.parse(readFileSync(file(), 'utf-8')) as Partial<RewindSettings>)
  } catch {
    return { ...DEFAULTS, captureEnabled: DEFAULTS.captureEnabled && defaultCaptureEnabled() }
  }
}

let liveExclusions: string[] | undefined

export function rewindQueryExclusions(): string[] {
  return liveExclusions ?? getPersistedRewindSettings().excludedApps
}

export function persistRewindSettings(next: RewindSettings): RewindSettings {
  const value = sanitize(next)
  liveExclusions = value.excludedApps
  try {
    writeFileSync(file(), JSON.stringify(value), 'utf-8')
  } catch (e) {
    console.warn('[rewind] failed to persist settings:', e)
  }
  return value
}
