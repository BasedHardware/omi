import { ipcMain } from 'electron'
import { helperProcess } from '../ocr/helperProcess'
import { getCurrentScreen, screenCacheFresh } from '../rewind/currentScreen'
import { rewindRoot } from '../rewind/paths'
import { getAppSettings } from '../appSettings'
import { readRewindFrame } from '../rewind/frameFile'
import { latestRewindFrame } from './db'

// Overall cap for a single read. The fast path (latest Rewind frame) is near-
// instant; this is the backstop for the one-off OCR of a stored frame so a wedged
// helper can never hang the chat send.
const READ_TIMEOUT_MS = 4500

// Read "what's on screen right now" as OCR text, for a chat message (either engine,
// main window or bar) and for dictation's word hints. "Screen Sharing in Chat" is
// checked HERE so no caller can miss it: off means no screen text at all. The FAST
// path is the hot in-memory cache (currentScreen), kept ~1s fresh in the background
// by the capture pipeline — an instant read, which is what makes the chat feel like
// it's looking live. The cold-start fallback below only runs before the cache has
// been seeded (app just started): the latest stored frame. It never takes a new
// screenshot: that is the capture_screen tool's job, when the user asks for it.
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
      // The switch may have gone off while this ran.
      if (res.ok && getAppSettings().chatScreenshotSharingEnabled) return res.fullText
    } catch {
      /* no screen text for this message */
    }
  }
  return ''
}

export function registerScreenHandlers(): void {
  ipcMain.handle('screen:readNow', async () =>
    Promise.race([
      readScreenText(),
      new Promise<string>((resolve) => setTimeout(() => resolve(''), READ_TIMEOUT_MS))
    ])
  )
}
