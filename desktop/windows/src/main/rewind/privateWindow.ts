import { desktopCapturer } from 'electron'
import { BUILT_IN_EXCLUDED_APPS } from '../../shared/rewindExclusions'
import { linuxWindowPrograms } from '../usage/linuxForeground'
import { listOpenWindows } from '../usage/nativeForeground'
import { isSensitiveTitle } from './captureDecision'
import { getRewindSettings } from './captureService'

/** Explorer's own surfaces. They are always there, also when the user excludes Explorer. */
const SHELL_CLASSES = new Set(['Progman', 'WorkerW', 'Shell_TrayWnd', 'Shell_SecondaryTrayWnd'])

/**
 * Is a login page, private window or excluded app on screen? Asked before a picture of
 * the whole screen, taken while Omi itself is usually in front, so every open window
 * counts. An excluded app is known by the program that owns the window, a login page or
 * private window by its title. A minimized window, or one on another virtual desktop, is
 * not in the picture. A window behind another one still counts: Windows does not tell
 * reliably whether the one in front is see-through.
 *
 * True or a throw means: take no picture.
 */
export async function privateWindowOnScreen(): Promise<boolean> {
  const windows = process.platform === 'linux' ? await linuxWindows() : windowsOnScreen()
  if (!windows) return true
  const { excludedApps } = getRewindSettings()
  return windows.some(
    ({ title, programs }) =>
      programs.length === 0 ||
      programs.some((program) => isExcludedProgram(program, excludedApps)) ||
      isSensitiveTitle(title)
  )
}

type OnScreen = { title: string; programs: string[] }

function windowsOnScreen(): OnScreen[] | null {
  return (
    listOpenWindows()
      ?.filter(
        (w) =>
          !w.minimized &&
          !w.cloaked &&
          !(w.rect && (w.rect.width <= 0 || w.rect.height <= 0)) &&
          !SHELL_CLASSES.has(w.className ?? '')
      )
      .map((w) => ({ title: w.title, programs: w.program ? [w.program] : [] })) ?? null
  )
}

/** X11 only: listing windows under Wayland opens a system picker instead. */
async function linuxWindows(): Promise<OnScreen[] | null> {
  if (process.env.XDG_SESSION_TYPE === 'wayland') return null
  const windows = await desktopCapturer.getSources({
    types: ['window'],
    thumbnailSize: { width: 0, height: 0 }
  })
  return Promise.all(
    windows.map(async (w) => ({
      title: w.name,
      programs: await linuxWindowPrograms(w.id.split(':')[1]) // "window:<X11 id>:0"
    }))
  )
}

/** The user's own entries match anywhere in the program name, as in Rewind. The built-in
 *  names match only its start, and a short one only as a whole word ("obs64" is OBS,
 *  "Obsidian" is not). */
function isExcludedProgram(program: string, userApps: string[]): boolean {
  const name = program.toLowerCase()
  const joined = name.replace(/\s+/g, '')
  return (
    userApps.some((app) => {
      const needle = app.toLowerCase().replace(/\s+/g, '')
      return needle !== '' && joined.includes(needle)
    }) ||
    BUILT_IN_EXCLUDED_APPS.some((app) => {
      const known = app.toLowerCase().replace(/\s+/g, '')
      return known.length > 4
        ? joined.startsWith(known)
        : name.startsWith(known) && !/^\p{L}/u.test(name.slice(known.length))
    })
  )
}
