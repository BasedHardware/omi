import { BrowserWindow, powerMonitor, nativeImage } from 'electron'
import { writeFileSync } from 'fs'
import { basename } from 'path'
import { getForegroundExePath, getForegroundWindowTitle } from '../usage/nativeForeground'
import { averageHash } from './frameHash'
import { shouldCaptureFrame } from './captureDecision'
import { rewindFramePath } from './paths'
import { helperProcess } from '../ocr/helperProcess'
import { insertRewindFrame } from '../ipc/db'
import { persistFrameOcr, type FrameContext } from './ocrPersist'
import { clearCurrentScreen, setCurrentScreen } from './currentScreen'
import { markRewindCaptured } from './captureSignal'
import { signalRewindOcrPending } from './ocrService'
import { getPersistedRewindSettings, persistRewindSettings } from './rewindSettings'
import {
  startCaptureDirective,
  setBaseCaptureInterval,
  setCaptureSignedIn
} from './captureDirective'
import { getRewindAccount, getRewindAccountEpoch, onRewindAccountChange } from './rewindAccount'
import { BUILT_IN_EXCLUDED_APPS } from '../../shared/rewindExclusions'
import { isRewindFrameSizeAllowed } from './frameFile'
import type { RewindSettings } from '../../shared/types'

const HASH_W = 16
const HASH_H = 9
const IDLE_THRESHOLD_SECONDS = 60

let locked = false
let lastHash: string | null = null
// Wall-clock ms the last frame was actually STORED, used by the keyframe anchor
// (a still-identical screen is force-captured once it's older than
// KEYFRAME_ANCHOR_MS so long-running static screens still appear in the timeline).
let lastCapturedAtMs: number | null = null
let powerListenersBound = false
// In-memory mirror of the persisted settings, loaded on first use so nobody ever works
// with, or saves, anything but the person's choices. updateRewindSettings() keeps it and
// the on-disk copy in sync.
let settings: RewindSettings | null = null

function bindPowerListeners(): void {
  if (powerListenersBound) return
  powerMonitor.on('lock-screen', () => (locked = true))
  powerMonitor.on('unlock-screen', () => (locked = false))
  powerListenersBound = true
}

onRewindAccountChange((account) => {
  clearCurrentScreen()
  lastHash = null
  lastCapturedAtMs = null
  setCaptureSignedIn(account !== null)
})

export type IngestResult = { captured: boolean; reason?: string }

// Single-flight guard so the background "current screen" OCR never stacks: the
// helper processes one frame at a time, and a captured frame arrives ~every second.
// If an OCR is already running we skip this frame — the cache stays ~1-2s fresh,
// which is plenty for the chat's instant read.
let screenOcrInFlight = false

/**
 * Keep the chat's hot "current screen" cache fresh: OCR a just-captured frame in
 * the background and store the text in {@link setCurrentScreen}, so the chat reads
 * it with zero latency. Also persists the OCR onto the frame so the slower
 * backfiller doesn't re-OCR it. Best-effort and NEVER awaited by the capture path.
 */
async function refreshCurrentScreen(
  frameId: number,
  jpeg: Buffer,
  context: FrameContext
): Promise<void> {
  // Skipped (an OCR is already running): this frame stays indexed=0, so the
  // backlog sweep must handle it — wake it rather than let it poll blindly.
  if (screenOcrInFlight) {
    signalRewindOcrPending()
    return
  }
  screenOcrInFlight = true
  const epoch = getRewindAccountEpoch()
  try {
    const res = await helperProcess.ocr(jpeg)
    if (epoch !== getRewindAccountEpoch()) {
      // If the frame is still there it is indexed=0, so the backlog sweep picks it up.
      signalRewindOcrPending()
      return
    }
    if (res.ok) {
      setCurrentScreen(res.fullText)
      // Persist per-line boxes (Track 4) alongside the flattened text so the search
      // highlight overlay has bounding boxes without re-OCR, and queue the text for
      // semantic indexing. This is the HOT path: it marks the frame indexed=1, so
      // the OCR backlog sweep never revisits it — if this did not enqueue, almost
      // nothing would ever be embedded. persistFrameOcr fuses the two so they
      // cannot drift apart again.
      persistFrameOcr(frameId, res.fullText, context, res.lines)
    } else {
      // OCR ran but found nothing usable; the frame is still indexed=0, so the
      // backlog sweep will retry it — wake it.
      signalRewindOcrPending()
    }
  } catch {
    /* best-effort: keep the last good cached value */
    // OCR threw; frame stays indexed=0 → the backlog sweep is the fallback.
    signalRewindOcrPending()
  } finally {
    screenOcrInFlight = false
  }
}

/**
 * Ingest one screen frame (JPEG bytes) sampled by the renderer's capture host
 * (a getUserMedia desktop stream → canvas, the app's proven efficient path).
 * Capture *acquisition* deliberately lives in the renderer so it never touches
 * Electron's heavyweight `desktopCapturer` full-resolution thumbnail path,
 * which froze the whole system when polled. The main process keeps the cheap
 * parts: foreground-window metadata, idle/lock/dup gating, and storage.
 * `epoch` is the account epoch when the frame arrived.
 */
export async function ingestRewindFrame(jpeg: Buffer, epoch: number): Promise<IngestResult> {
  const account = getRewindAccount()
  if (account === null) return { captured: false, reason: 'signed-out' }
  if (epoch !== getRewindAccountEpoch()) return { captured: false, reason: 'account-changed' }
  if (!getRewindSettings().captureEnabled) return { captured: false, reason: 'disabled' }
  if (!isRewindFrameSizeAllowed(jpeg.length)) return { captured: false, reason: 'frame-too-large' }

  // NOTE: we don't skip capture while an Omi window is focused. The main window is
  // no longer content-protected, so Omi appears in the Rewind timeline like any
  // other app; the timeline keeps filling (and the chat's screen cache stays fresh)
  // even while Omi is focused. The dedup hash below still skips unchanged frames.

  let win = { app: '', title: '', processName: '' }
  const exe = getForegroundExePath()
  if (exe) {
    const proc = basename(exe).replace(/\.exe$/i, '')
    win = {
      app: proc ? proc.charAt(0).toUpperCase() + proc.slice(1) : '',
      title: '',
      processName: proc
    }
  }
  win.title = getForegroundWindowTitle() ?? ''
  if (!win.app || !win.title) {
    try {
      const info = await helperProcess.windowInfo()
      if (!win.app) {
        win.app = info.app || info.processName || ''
        win.processName = win.processName || info.processName || ''
      }
      if (!win.title) win.title = info.title || ''
    } catch {
      /* helper unavailable */
    }
  }

  const image = nativeImage.createFromBuffer(jpeg)
  if (image.isEmpty()) return { captured: false, reason: 'decode-failed' }

  const small = image.resize({ width: HASH_W, height: HASH_H })
  const hash = averageHash(small.toBitmap(), HASH_W * HASH_H)

  const nowMs = Date.now()
  const decision = shouldCaptureFrame({
    locked,
    idleSeconds: powerMonitor.getSystemIdleTime(),
    idleThresholdSeconds: IDLE_THRESHOLD_SECONDS,
    busy: false,
    appName: win.app,
    processName: win.processName,
    windowTitle: win.title,
    excludedApps: [...BUILT_IN_EXCLUDED_APPS, ...getRewindSettings().excludedApps],
    hash,
    lastHash,
    nowMs,
    lastCapturedAtMs
  })
  if (!decision.capture) return { captured: false, reason: decision.reason }
  if (epoch !== getRewindAccountEpoch()) return { captured: false, reason: 'account-changed' }

  try {
    const ts = nowMs
    const path = rewindFramePath(account, ts)
    writeFileSync(path, jpeg)
    const { width, height } = image.getSize()
    const id = insertRewindFrame({
      ts,
      app: win.app,
      windowTitle: win.title,
      processName: win.processName,
      ocrText: '',
      imagePath: path,
      width,
      height,
      indexed: 0
    })
    lastHash = hash
    lastCapturedAtMs = ts
    // Publish the cheap "newest frame changed" signal so the assistant coordinator
    // can skip its 3s DB poll while capture is idle/paused (nothing new to read).
    markRewindCaptured(ts)
    // Update the chat's hot "current screen" cache from this fresh frame, in the
    // background (single-flight). Not awaited: capture cadence must not wait on OCR.
    // The foreground app/title we just resolved goes with it — it is embedded with
    // the OCR text, and it is the same metadata written onto the frame row above.
    void refreshCurrentScreen(id, jpeg, { app: win.app, windowTitle: win.title })
    return { captured: true }
  } catch (e) {
    console.error('[rewind] capture failed:', (e as Error).message)
    return { captured: false, reason: 'write-failed' }
  }
}

/** Bind power listeners and start the capture directive. The renderer drives cadence. */
export function startRewindCapture(): void {
  bindPowerListeners()
  // Own the runtime capture directive (battery cadence now; sleep/lock later) and
  // seed it with the user's base interval so the renderer paces correctly.
  startCaptureDirective(getRewindSettings().intervalMs)
}

/** Update the live settings and persist them so the choice survives restarts. */
export function updateRewindSettings(next: RewindSettings): void {
  settings = persistRewindSettings(next)
  // Re-derive the effective cadence (base × battery) from the new base interval.
  setBaseCaptureInterval(settings.intervalMs)
}

/** Tell every window, so the capture host re-paces at once and no window saves old values. */
export function announceRewindSettings(): void {
  for (const w of BrowserWindow.getAllWindows()) {
    w.webContents.send('rewind:settings', getRewindSettings())
  }
}

export function getRewindSettings(): RewindSettings {
  return (settings ??= getPersistedRewindSettings())
}
