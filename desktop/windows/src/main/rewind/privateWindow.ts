import { desktopCapturer } from 'electron'
import { getAutomationTargetExePath } from '../automation/foregroundTarget'
import { windowExclusion } from './captureDecision'
import { appFromExePath, captureExcludedApps, foregroundWindow } from './captureService'

/**
 * Is a login page, private window or excluded app on screen? Rewind's capture
 * exclusions, for a whole-screen picture taken while Omi itself is usually in front.
 * So the window in front is not enough: also check the app the user came from, and
 * the title of every window that is open and not minimized.
 *
 * True or a throw means: take no picture.
 */
export async function privateWindowOnScreen(): Promise<boolean> {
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
  if (previousExe && windowExclusion({ appName: appFromExePath(previousExe).app, excludedApps })) {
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
