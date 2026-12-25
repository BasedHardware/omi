import { beforeEach, describe, expect, it, vi } from 'vitest'

const state = vi.hoisted(() => ({
  handlers: new Map<string, () => Promise<string>>(),
  sharing: true,
  cachedText: '',
  latestFrame: vi.fn(),
  readRewindFrame: vi.fn(),
  ocr: vi.fn(),
  front: { app: 'Omi', title: 'Omi', processName: 'omi' },
  previousExe: null as string | null,
  windows: [] as string[]
}))

const getSources = vi.hoisted(() => vi.fn())

vi.mock('electron', () => ({
  ipcMain: {
    handle: (channel: string, handler: () => Promise<string>) =>
      state.handlers.set(channel, handler)
  },
  desktopCapturer: { getSources }
}))
vi.mock('./db', () => ({ latestRewindFrame: () => state.latestFrame() }))
vi.mock('../ocr/helperProcess', () => ({
  helperProcess: { ocr: (jpeg: Buffer) => state.ocr(jpeg) }
}))
vi.mock('../rewind/currentScreen', () => ({
  getCurrentScreen: () => ({ text: state.cachedText, ts: state.cachedText ? Date.now() : 0 }),
  screenCacheFresh: () => state.cachedText !== ''
}))
vi.mock('../rewind/sourceId', () => ({ getPrimarySourceId: async () => null }))
vi.mock('../rewind/paths', () => ({ rewindRoot: () => '/rewind' }))
vi.mock('../rewind/frameFile', () => ({
  readRewindFrame: (...args: unknown[]) => state.readRewindFrame(...args)
}))
vi.mock('../appSettings', () => ({
  getAppSettings: () => ({ chatScreenshotSharingEnabled: state.sharing })
}))
vi.mock('../automation/foregroundTarget', () => ({
  getAutomationTargetExePath: () => state.previousExe
}))
vi.mock('../rewind/captureService', () => ({
  foregroundWindow: async () => state.front,
  captureExcludedApps: () => ['1Password', 'Signal'],
  appFromExePath: (exe: string) => ({ app: exe.split('\\').pop(), processName: '' })
}))

import { registerScreenHandlers } from './screen'

const read = (): Promise<string> => state.handlers.get('screen:readNow')!()
const screenshots = (): number =>
  getSources.mock.calls.filter(([o]) => o.types.includes('screen')).length

beforeEach(() => {
  vi.clearAllMocks()
  state.handlers.clear()
  state.sharing = true
  state.cachedText = ''
  state.front = { app: 'Omi', title: 'Omi', processName: 'omi' }
  state.previousExe = null
  state.windows = ['Omi', 'Notes']
  state.latestFrame.mockReturnValue({ imagePath: '/rewind/frame.jpg', ocrText: '' })
  state.readRewindFrame.mockResolvedValue(Buffer.from('jpeg'))
  state.ocr.mockResolvedValue({ ok: true, fullText: 'screen text' })
  getSources.mockImplementation(async ({ types }: { types: string[] }) =>
    types.includes('window')
      ? state.windows.map((name, i) => ({ id: `window:${i}:0`, name }))
      : [
          {
            id: 'screen:0:0',
            thumbnail: { isEmpty: () => false, toJPEG: () => Buffer.from('shot') }
          }
        ]
  )
  registerScreenHandlers()
})

describe('screen:readNow', () => {
  it('reads an unindexed frame through the guarded Rewind reader', async () => {
    await expect(read()).resolves.toBe('screen text')
    expect(state.readRewindFrame).toHaveBeenCalledWith('/rewind', '/rewind/frame.jpg')
    expect(state.ocr).toHaveBeenCalledWith(Buffer.from('jpeg'))
  })

  it('hands out the live screen text while Screen Sharing in Chat is on', async () => {
    state.cachedText = 'live text'
    await expect(read()).resolves.toBe('live text')
  })

  it('hands out nothing, from any source, while Screen Sharing in Chat is off', async () => {
    state.sharing = false
    state.cachedText = 'live text'
    await expect(read()).resolves.toBe('')

    state.cachedText = ''
    state.latestFrame.mockReturnValue({ imagePath: '/rewind/frame.jpg', ocrText: 'stored text' })
    await expect(read()).resolves.toBe('')

    state.latestFrame.mockReturnValue(null)
    await expect(read()).resolves.toBe('')
    expect(state.ocr).not.toHaveBeenCalled()
    expect(getSources).not.toHaveBeenCalled()
  })
})

describe('the one-off screenshot, when Rewind has no frame', () => {
  beforeEach(() => state.latestFrame.mockReturnValue(null))

  it('is taken when nothing private is open', async () => {
    await expect(read()).resolves.toBe('screen text')
    expect(screenshots()).toBe(1)
  })

  it.each([
    ['a login page is in front', () => (state.front.title = 'Log in to Example')],
    ['an excluded app is in front', () => (state.front.app = '1Password')],
    ['the user came to Omi from an excluded app', () => (state.previousExe = 'C:\\x\\signal.exe')],
    ['a private window is open behind Omi', () => state.windows.push('Example - InPrivate')],
    ['an excluded app is open behind Omi', () => state.windows.push('1Password')]
  ])('is not taken when %s', async (_name, arrange) => {
    arrange()
    await expect(read()).resolves.toBe('')
    expect(screenshots()).toBe(0)
    expect(state.ocr).not.toHaveBeenCalled()
  })

  it('is not taken when the open windows cannot be listed', async () => {
    getSources.mockRejectedValue(new Error('no portal'))
    await expect(read()).resolves.toBe('')
    expect(state.ocr).not.toHaveBeenCalled()
  })
})
