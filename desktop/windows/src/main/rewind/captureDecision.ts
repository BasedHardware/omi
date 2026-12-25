import { hammingDistance } from './frameHash'
import { SENSITIVE_WINDOW_MARKERS } from '../../shared/rewindExclusions'

/** Max bit difference for two frames to count as "the same screen" → skip. */
export const DUP_HAMMING_THRESHOLD = 4

/**
 * A duplicate frame is skipped only while it's within this window of the last
 * STORED frame; past it, a still-identical screen is force-captured as a periodic
 * "keyframe" anchor so a long-running static screen still appears in the timeline.
 * Mirrors macOS `frameDedupeMaxInterval = 30.0` (RewindIndexer.swift:26).
 */
export const KEYFRAME_ANCHOR_MS = 30_000

export type CaptureState = {
  locked: boolean
  idleSeconds: number
  idleThresholdSeconds: number
  busy: boolean
  appName: string
  /** Foreground process name (e.g. "chrome"); matched alongside appName. */
  processName?: string
  /** Foreground window title; matched against sensitive markers (login/private). */
  windowTitle?: string
  excludedApps: string[]
  hash: string
  lastHash: string | null
  /** Wall-clock time of this decision (ms). */
  nowMs: number
  /** Wall-clock time the last frame was actually STORED (ms), or null if none yet. */
  lastCapturedAtMs: number | null
}

export type CaptureDecision =
  | { capture: true }
  | { capture: false; reason: 'locked' | 'idle' | 'busy' | 'excluded' | 'sensitive' | 'duplicate' }

// Case-insensitive substring match so a user entry like "chrome" excludes
// "Google Chrome" (and the "chrome" process). Matched against the friendly app
// name and the process name; empty entries never match.
function isExcluded(appName: string, processName: string, excludedApps: string[]): boolean {
  const haystack = `${appName} ${processName}`.toLowerCase()
  return excludedApps.some((e) => {
    const needle = e.trim().toLowerCase()
    return needle.length > 0 && haystack.includes(needle)
  })
}

// True when the window title looks like a login / password / private-browsing
// screen — so Rewind skips it even when the app itself isn't excluded (e.g. a
// login page in a normal browser).
function isSensitiveTitle(windowTitle: string): boolean {
  const t = windowTitle.toLowerCase()
  return SENSITIVE_WINDOW_MARKERS.some((m) => t.includes(m))
}

/** Why a window must not be captured, or null when it may be. The one rule for every
 *  picture of the screen Omi takes on its own: Rewind frames and the one-off chat
 *  screenshot (ipc/screen.ts). */
export function windowExclusion(w: {
  appName: string
  processName?: string
  windowTitle?: string
  excludedApps: string[]
}): 'excluded' | 'sensitive' | null {
  if (isExcluded(w.appName, w.processName ?? '', w.excludedApps)) return 'excluded'
  return isSensitiveTitle(w.windowTitle ?? '') ? 'sensitive' : null
}

export function shouldCaptureFrame(s: CaptureState): CaptureDecision {
  if (s.locked) return { capture: false, reason: 'locked' }
  if (s.busy) return { capture: false, reason: 'busy' }
  if (s.idleSeconds >= s.idleThresholdSeconds) return { capture: false, reason: 'idle' }
  const exclusion = windowExclusion(s)
  if (exclusion) return { capture: false, reason: exclusion }
  if (s.lastHash && hammingDistance(s.hash, s.lastHash) <= DUP_HAMMING_THRESHOLD) {
    // Skip as a duplicate only within the keyframe window of the last stored
    // frame. Past that window (or if nothing has been stored yet) force-capture
    // so a static screen still lands a periodic anchor in the timeline.
    const withinAnchorWindow =
      s.lastCapturedAtMs != null && s.nowMs - s.lastCapturedAtMs <= KEYFRAME_ANCHOR_MS
    if (withinAnchorWindow) return { capture: false, reason: 'duplicate' }
  }
  return { capture: true }
}
