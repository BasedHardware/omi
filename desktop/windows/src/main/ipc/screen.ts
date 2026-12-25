import { ipcMain, desktopCapturer } from 'electron'
import { helperProcess } from '../ocr/helperProcess'
import { getPrimarySourceId } from '../rewind/sourceId'
import { getCurrentScreen, screenCacheFresh } from '../rewind/currentScreen'
import { rewindRoot } from '../rewind/paths'
import { windowExclusion } from '../rewind/captureDecision'
import { appFromExePath, captureExcludedApps, foregroundWindow } from '../rewind/captureService'
import { getAutomationTargetExePath } from '../automation/foregroundTarget'
import { getAppSettings } from '../appSettings'
import { readRewindFrame } from '../rewind/frameFile'
import { latestRewindFrame } from './db'

// Overall cap for a single read. The fast path (latest Rewind frame) is near-
// instant; this is the backstop for the desktopCapturer fallback so a wedged
// capture can never hang the chat send.
const READ_TIMEOUT_MS = 4500

// Rewind's capture exclusions (login and private windows, excluded apps), applied to
// a whole-screen picture taken while Omi itself is usually in front. So the window
// in front is not enough: also check the app the user came from, and the title of
// every window that is open and not minimized.
async function privateWindowOnScreen(): Promise<boolean> {
  // Listing windows under Wayland opens a system picker instead. Nothing can be
  // checked there, so treat the screen as private.
  if (process.platform === 'linux' && process.env.XDG_SESSION_TYPE === 'wayland') return true
  const excludedApps = captureExcludedApps()
  const front = await foregroundWindow()
  if (
    windowExclusion({
      appName: front.app,
      processName: front.processName,
      windowTitle: front.title,
      excludedApps
    })
  ) {
    return true
  }
  const previousExe = getAutomationTargetExePath()
  if (
    previousExe &&
    windowExclusion({ appName: appFromExePath(previousExe).app, excludedApps })
  ) {
    return true
  }
  const windows = await desktopCapturer.getSources({
    types: ['window'],
    thumbnailSize: { width: 0, height: 0 }
  })
  return windows.some((w) =>
    windowExclusion({ appName: w.name, windowTitle: w.name, excludedApps })
  )
}

// Last-resort: capture the primary screen via desktopCapturer and OCR it. Slow
// (getSources can take seconds) and would include Omi's own window, so it's only
// used when Rewind has no frame yet (capture just enabled / disabled).
async function desktopCapturerOcr(): Promise<string> {
  try {
    if (await privateWindowOnScreen()) {
      console.log('[screen:readNow] private or excluded window open; no screenshot')
      return ''
    }
    const primaryId = await getPrimarySourceId().catch((error: unknown) => {
      console.warn('[screen:readNow] primary source lookup failed; falling back to first screen:', error)
      return null
    })
    const sources = await desktopCapturer.getSources({
      types: ['screen'],
      thumbnailSize: { width: 1920, height: 1080 }
    })
    const source = (primaryId ? sources.find((s) => s.id === primaryId) : undefined) ?? sources[0]
    if (!source || source.thumbnail.isEmpty()) return ''
    const res = await helperProcess.ocr(source.thumbnail.toJPEG(80))
    return res.ok ? res.fullText : ''
  } catch {
    return ''
  }
}

// Read "what's on screen right now" as OCR text, for a chat message (either engine,
// main window or bar) and for dictation's word hints. "Screen Sharing in Chat" is
// checked HERE so no caller can miss it: off means no screen text at all. The FAST path is the hot in-memory
// cache (currentScreen), kept ~1s fresh in the background by the capture pipeline —
// an instant read, which is what makes the chat feel like it's looking live. The
// cold-start fallbacks below only run before the cache has been seeded (capture just
// enabled / app just started): the latest stored frame's OCR, then a one-off
// desktopCapturer grab as a last resort.
async function readScreenText(): Promise<string> {
  if (!getAppSettings().chatScreenshotSharingEnabled) return ''
  const cached = getCurrentScreen()
  if (cached.text && cached.text.trim() && screenCacheFresh(Date.now())) {
    console.log(
      `[screen:readNow] cache hit ${Math.round((Date.now() - cached.ts) / 1000)}s old, ${cached.text.length} chars`
    )
    return cached.text
  }
  // Seeded this session but stale (capture paused on idle/lock/excluded-app) — don't
  // pass off old text as the screen "right now"; send nothing this message.
  if (cached.ts !== 0) {
    console.log(
      `[screen:readNow] stale cache ${Math.round((Date.now() - cached.ts) / 1000)}s old; skipping (capture paused)`
    )
    return ''
  }

  // Cold cache — never seeded this session — seed from the most-recent stored frame's OCR if present.
  const frame = latestRewindFrame()
  if (frame?.ocrText && frame.ocrText.trim()) {
    console.log(`[screen:readNow] cold cache; latest frame OCR ${frame.ocrText.length} chars`)
    return frame.ocrText
  }
  // The stored frame exists but isn't OCR'd yet — OCR it once to bootstrap.
  if (frame) {
    try {
      const jpeg = await readRewindFrame(rewindRoot(), frame.imagePath)
      const res = await helperProcess.ocr(jpeg)
      if (res.ok) return res.fullText
    } catch {
      /* fall through to desktopCapturer */
    }
  }
  // No usable Rewind frame at all (capture off / just started) — last resort.
  const text = await desktopCapturerOcr()
  console.log(`[screen:readNow] cold cache; desktopCapturer fallback ${text.length} chars`)
  return text
}

export function registerScreenHandlers(): void {
  ipcMain.handle('screen:readNow', async () =>
    Promise.race([
      readScreenText(),
      new Promise<string>((resolve) => setTimeout(() => resolve(''), READ_TIMEOUT_MS))
    ])
  )
}
