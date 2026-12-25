// captureScreenToFile() — the raw Windows screen grab. Electron is mocked with a
// fake desktopCapturer/screen and a real temp userData dir, so we exercise source
// selection, the JPEG file write + path return, temp-file pruning, and the failure
// path without a display.

import { describe, it, expect, beforeEach, afterAll, vi } from 'vitest'
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  rmSync,
  utimesSync,
  writeFileSync
} from 'fs'
import { tmpdir } from 'os'
import { basename, join } from 'path'

const userDataDir = mkdtempSync(join(tmpdir(), 'omi-capture-test-'))

// Mutable capture behavior the tests flip. Hoisted so vi.mock can close over it.
const state = vi.hoisted(() => ({
  sources: [] as Array<{
    id: string
    display_id: string
    thumbnail: { isEmpty: () => boolean; toJPEG: (q: number) => Buffer }
  }>,
  cursorDisplayId: 1,
  throwOnCursor: false,
  windows: [] as OpenWindow[] | null,
  linuxPrograms: {} as Record<string, string[]>,
  userApps: [] as string[],
  pictures: 0
}))

vi.mock('../rewind/captureService', () => ({
  getRewindSettings: () => ({ excludedApps: state.userApps })
}))
vi.mock('../usage/nativeForeground', () => ({ listOpenWindows: () => state.windows }))
vi.mock('../usage/linuxForeground', () => ({
  linuxWindowPrograms: async (id: string) => state.linuxPrograms[id] ?? []
}))

vi.mock('electron', () => ({
  app: { getPath: (): string => userDataDir },
  desktopCapturer: {
    getSources: async ({ types }: { types: string[] }): Promise<unknown[]> => {
      if (types.includes('window')) {
        if (!state.windows) throw new Error('no portal')
        return state.windows.map(({ title }, i) => ({ id: `window:${i + 1}:0`, name: title }))
      }
      state.pictures++
      return state.sources
    }
  },
  screen: {
    getCursorScreenPoint: (): { x: number; y: number } => {
      if (state.throwOnCursor) throw new Error('no display')
      return { x: 10, y: 10 }
    },
    getDisplayNearestPoint: (): {
      id: number
      size: { width: number; height: number }
      scaleFactor: number
    } => ({
      id: state.cursorDisplayId,
      size: { width: 1600, height: 900 },
      scaleFactor: 2
    }),
    on: (): void => {}
  }
}))

import type { OpenWindow } from '../usage/nativeForeground'
import { captureScreenToFile } from './screenCapture'

const jpegBytes = Buffer.from([0xff, 0xd8, 0xff, 0xd9]) // token JPEG SOI/EOI
function fakeSource(id: string, displayId: number, empty = false): (typeof state.sources)[number] {
  return {
    id,
    display_id: String(displayId),
    thumbnail: { isEmpty: () => empty, toJPEG: () => (empty ? Buffer.alloc(0) : jpegBytes) }
  }
}

const win = (
  program: string | null,
  title: string,
  more: Partial<OpenWindow> = {}
): OpenWindow => ({
  program,
  title,
  className: 'App',
  minimized: false,
  cloaked: false,
  rect: { x: 0, y: 0, width: 800, height: 600 },
  ...more
})

const screenshotsDir = join(userDataDir, 'chat-screenshots')

beforeEach(() => {
  state.sources = [fakeSource('screen:0', 1), fakeSource('screen:1', 2)]
  state.cursorDisplayId = 1
  state.throwOnCursor = false
  state.windows = [win('notepad', 'Notes - Notepad')]
  state.linuxPrograms = {}
  state.userApps = []
  vi.stubGlobal('process', { ...process, platform: 'win32' })
  state.pictures = 0
  rmSync(screenshotsDir, { recursive: true, force: true })
})

afterAll(() => {
  vi.unstubAllGlobals()
  rmSync(userDataDir, { recursive: true, force: true })
})

describe('captureScreenToFile', () => {
  it('writes a JPEG under the cursor display and returns its path', async () => {
    const path = await captureScreenToFile()
    expect(path.startsWith(screenshotsDir)).toBe(true)
    expect(path.endsWith('.jpg')).toBe(true)
    expect(existsSync(path)).toBe(true)
  })

  it('selects the source matching the display under the cursor', async () => {
    // Only display 2 has a capturable frame; the cursor is on display 2.
    state.cursorDisplayId = 2
    state.sources = [fakeSource('screen:0', 1, true), fakeSource('screen:1', 2)]
    const path = await captureScreenToFile()
    expect(existsSync(path)).toBe(true) // picked screen:1 (non-empty), not the empty screen:0
  })

  it('prunes stale screenshots but keeps the fresh capture', async () => {
    mkdirSync(screenshotsDir, { recursive: true })
    const stale = join(screenshotsDir, 'screenshot-1.jpg')
    writeFileSync(stale, jpegBytes)
    const twoHoursAgo = Date.now() / 1000 - 2 * 60 * 60
    utimesSync(stale, twoHoursAgo, twoHoursAgo)

    const fresh = await captureScreenToFile()

    expect(existsSync(stale)).toBe(false) // pruned (older than 1h)
    expect(existsSync(fresh)).toBe(true)
    const remaining = readdirSync(screenshotsDir).filter((f) => f.endsWith('.jpg'))
    expect(remaining).toEqual([basename(fresh)])
  })

  it('throws when no display can be captured', async () => {
    state.sources = []
    await expect(captureScreenToFile()).rejects.toThrow('Failed to capture screen')
  })

  it('throws when the captured frame is empty', async () => {
    state.sources = [fakeSource('screen:0', 1, true)]
    await expect(captureScreenToFile()).rejects.toThrow('Failed to capture screen')
  })
})

describe('private, login and excluded windows', () => {
  const refused = async (): Promise<void> => {
    await expect(captureScreenToFile()).rejects.toThrow('No screenshot was taken')
    expect(state.pictures).toBe(0)
    expect(existsSync(screenshotsDir)).toBe(false)
  }
  const taken = async (): Promise<void> =>
    expect(existsSync(await captureScreenToFile())).toBe(true)

  it.each([
    ['Winword', 'winword', 'Salary.docx - Word'],
    ['Olk', 'olk', 'Mail - Me - Outlook'],
    ['Signal', 'Signal', ''] // a window without a title
  ])('the user excluded %s: its program decides, not its title', async (app, program, title) => {
    state.windows!.push(win(program, title))
    await taken()
    state.userApps = [app]
    state.pictures = 0
    rmSync(screenshotsDir, { recursive: true, force: true })
    await refused()
  })

  it.each([
    ['msedge', 'LinkedIn Jobs - Microsoft Edge'],
    ['Obsidian', 'My vault - Obsidian v1.8'],
    ['chrome', 'Observability - Google Chrome'],
    ['bloomberg', 'Bloomberg'],
    ['chrome', 'How to use OBS and Loom - Google Chrome']
  ])('a built-in name inside another name does not count: %s, "%s"', async (program, title) => {
    state.windows!.push(win(program, title))
    await taken()
  })

  it.each([
    'obs64',
    'Loom',
    '1Password',
    'KeePassXC',
    'ProtonPass',
    'SnippingTool',
    'keeperpasswordmanager'
  ])('a built-in app counts by its program: %s', async (program) => {
    state.windows!.push(win(program, 'Untitled'))
    await refused()
  })

  it.each(['Log in to Example', 'Example - InPrivate', 'New Incognito tab'])(
    'a login or private window counts by its title: %s',
    async (title) => {
      state.windows!.push(win('chrome', title))
      await refused()
    }
  )

  it.each([
    ['minimized', { minimized: true }],
    ['on another desktop', { cloaked: true }],
    ['without any area', { rect: { x: 0, y: 0, width: 0, height: 0 } }]
  ])('a window that is %s cannot be in the picture', async (_name, more) => {
    state.windows!.push(win('1Password', 'Log in', more))
    await taken()
  })

  it('excluding Explorer does not mean the desktop and the taskbar', async () => {
    state.userApps = ['explorer']
    state.windows!.push(win('explorer', 'Program Manager', { className: 'Progman' }))
    state.windows!.push(win('explorer', '', { className: 'Shell_TrayWnd' }))
    await taken()
    state.windows!.push(win('explorer', 'Documents', { className: 'CabinetWClass' }))
    state.pictures = 0
    rmSync(screenshotsDir, { recursive: true, force: true })
    await refused()
  })

  it('takes none when the windows, or the program of one, cannot be read', async () => {
    state.windows = [win(null, 'Something')]
    await refused()
    state.windows = null
    await refused()
  })

  it('checks the program on Linux too', async () => {
    vi.stubGlobal('process', { ...process, platform: 'linux', env: {} })
    state.windows = [win(null, 'LinkedIn Jobs'), win(null, 'Untitled')]
    state.linuxPrograms = { '1': ['firefox', 'Navigator'], '2': ['gedit'] }
    await taken()
    state.linuxPrograms['2'] = ['electron', 'Bitwarden']
    state.pictures = 0
    rmSync(screenshotsDir, { recursive: true, force: true })
    await refused()
    state.linuxPrograms['2'] = []
    await refused()
  })
})
