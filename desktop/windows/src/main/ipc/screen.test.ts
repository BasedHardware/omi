import { beforeEach, describe, expect, it, vi } from 'vitest'

const state = vi.hoisted(() => ({
  handlers: new Map<string, () => Promise<string>>(),
  getSources: vi.fn(async () => []),
  latestFrame: vi.fn(),
  readRewindFrame: vi.fn(),
  ocr: vi.fn()
}))

vi.mock('electron', () => ({
  ipcMain: {
    handle: (channel: string, handler: () => Promise<string>) =>
      state.handlers.set(channel, handler)
  },
  desktopCapturer: { getSources: state.getSources }
}))
vi.mock('./db', () => ({ latestRewindFrame: () => state.latestFrame() }))
vi.mock('../ocr/helperProcess', () => ({
  helperProcess: { ocr: (jpeg: Buffer) => state.ocr(jpeg) }
}))
vi.mock('../rewind/currentScreen', () => ({
  CACHE_FRESH_MS: 30_000,
  getCurrentScreen: () => ({ text: '', ts: 0 }),
  screenCacheFresh: () => false
}))
vi.mock('../rewind/sourceId', () => ({ getPrimarySourceId: () => null }))
vi.mock('../rewind/paths', () => ({ rewindRoot: () => '/rewind' }))
vi.mock('../rewind/frameFile', () => ({
  readRewindFrame: (...args: unknown[]) => state.readRewindFrame(...args)
}))

import { registerScreenHandlers } from './screen'

describe('screen:readNow', () => {
  beforeEach(() => {
    state.handlers.clear()
    state.latestFrame.mockReturnValue({
      imagePath: '/rewind/frame.jpg',
      ocrText: '',
      ts: Date.now()
    })
    state.readRewindFrame.mockResolvedValue(Buffer.from('jpeg'))
    state.ocr.mockResolvedValue({ ok: true, fullText: 'screen text' })
    registerScreenHandlers()
  })

  it('reads an unindexed frame through the guarded Rewind reader', async () => {
    const handler = state.handlers.get('screen:readNow')
    expect(handler).toBeDefined()
    await expect(handler!()).resolves.toBe('screen text')
    expect(state.readRewindFrame).toHaveBeenCalledWith('/rewind', '/rewind/frame.jpg')
    expect(state.ocr).toHaveBeenCalledWith(Buffer.from('jpeg'))
  })

  it('does not pass off an old stored frame as the current screen', async () => {
    const old = { imagePath: '/rewind/frame.jpg', ocrText: 'yesterday', ts: Date.now() - 60_000 }
    state.latestFrame.mockReturnValue(old)
    await expect(state.handlers.get('screen:readNow')!()).resolves.toBe('')
    // Nor does it take a new picture: the user has screen capture switched off.
    expect(state.getSources).not.toHaveBeenCalled()
  })
})
