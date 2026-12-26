// While no account is open, history requests are answered with nothing: rows may still be
// there from an erase that is not finished.
import { beforeEach, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  handlers: new Map<string, (...args: unknown[]) => Promise<unknown>>(),
  read: vi.fn(() => ['row'])
}))
vi.mock('electron', () => ({
  ipcMain: { handle: (name: string, fn: never) => void h.handlers.set(name, fn) },
  BrowserWindow: {}
}))
vi.mock('./db', () => ({
  listRewindFrames: h.read,
  listRewindFramesSampled: h.read,
  rewindDayBounds: h.read,
  rewindFrameCount: h.read,
  getRewindFrameOcrLines: h.read,
  searchRewindFrames: h.read
}))
vi.mock('../rewind/sourceId', () => ({}))
vi.mock('../rewind/rewindGrouping', () => ({ groupFrames: (f: unknown) => f }))
vi.mock('../rewind/embeddingService', () => ({ embedRewindQuery: async () => null }))
vi.mock('../rewind/captureService', () => ({}))
vi.mock('../rewind/captureDirective', () => ({}))
vi.mock('../rewind/retentionRunner', () => ({}))
vi.mock('../rewind/rebuildIndex', () => ({}))
vi.mock('../rewind/frameFile', () => ({}))

import { setRewindAccount } from '../rewind/rewindAccount'
import { registerRewindHandlers } from './rewind'

const ask = (name: string): Promise<unknown> => h.handlers.get(`rewind:${name}`)!({}, 'word')

beforeEach(() => {
  h.read.mockClear()
  registerRewindHandlers()
})

it.each([
  ['frames', []],
  ['framesSampled', []],
  ['dayBounds', null],
  ['frameCount', 0],
  ['frameOcrLines', []],
  ['search', []]
])('%s is empty until an account is open', async (name, none) => {
  setRewindAccount(null)
  expect(await ask(name)).toEqual(none)
  expect(h.read).not.toHaveBeenCalled()
  setRewindAccount('a')
  expect(await ask(name)).toEqual(['row'])
})
