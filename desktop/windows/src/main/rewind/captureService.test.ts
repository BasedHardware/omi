// Capture belongs to the signed-in account: nothing is stored while signed out, and a
// frame or OCR result that started under one account is dropped when it changes.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  send: vi.fn(),
  writeFileSync: vi.fn(),
  insertRewindFrame: vi.fn(() => 1),
  persistFrameOcr: vi.fn(),
  signalRewindOcrPending: vi.fn(),
  windowInfo: vi.fn(async () => ({ app: 'Notes', title: 'Draft', processName: 'notes' })),
  ocr: vi.fn()
}))

vi.mock('electron', () => ({
  powerMonitor: { on: vi.fn(), getSystemIdleTime: () => 0, isOnBatteryPower: () => false },
  nativeImage: {
    createFromBuffer: () => ({
      isEmpty: () => false,
      resize: () => ({ toBitmap: () => Buffer.alloc(16 * 9 * 4) }),
      getSize: () => ({ width: 10, height: 10 })
    })
  },
  BrowserWindow: {
    getAllWindows: () => [{ isDestroyed: () => false, webContents: { send: h.send } }]
  }
}))
vi.mock('fs', () => ({ writeFileSync: h.writeFileSync }))
vi.mock('../usage/nativeForeground', () => ({
  getForegroundExePath: () => null,
  getForegroundWindowTitle: () => null
}))
vi.mock('../ocr/helperProcess', () => ({ helperProcess: { windowInfo: h.windowInfo, ocr: h.ocr } }))
vi.mock('../ipc/db', () => ({ insertRewindFrame: h.insertRewindFrame }))
vi.mock('./paths', () => ({
  rewindFramePath: (uid: string, ts: number) => `/rewind/${uid}/${ts}.jpg`
}))
vi.mock('./ocrPersist', () => ({ persistFrameOcr: h.persistFrameOcr }))
vi.mock('./ocrService', () => ({ signalRewindOcrPending: h.signalRewindOcrPending }))
vi.mock('./captureSignal', () => ({ markRewindCaptured: vi.fn() }))
vi.mock('./rewindSettings', () => ({
  getPersistedRewindSettings: () => ({ captureEnabled: true, excludedApps: [] }),
  persistRewindSettings: vi.fn()
}))

import { ingestRewindFrame } from './captureService'
import { getCurrentScreen, setCurrentScreen } from './currentScreen'
import { getRewindAccountEpoch, setRewindAccount } from './rewindAccount'

const frame = Buffer.from('jpeg')
const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0))

function deferred<T>(): { promise: Promise<T>; resolve: (v: T) => void } {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

beforeEach(() => {
  vi.clearAllMocks()
  h.ocr.mockResolvedValue({ ok: true, fullText: 'text', lines: [] })
})
afterEach(() => setRewindAccount(null))

describe('Rewind capture and the signed-in account', () => {
  it('stores nothing while signed out', async () => {
    expect(await ingestRewindFrame(frame, getRewindAccountEpoch())).toEqual({
      captured: false,
      reason: 'signed-out'
    })
    expect(h.writeFileSync).not.toHaveBeenCalled()
    expect(h.insertRewindFrame).not.toHaveBeenCalled()
  })

  it('stores a frame while signed in', async () => {
    setRewindAccount('a')
    expect(await ingestRewindFrame(frame, getRewindAccountEpoch())).toEqual({ captured: true })
    await flush()
    expect(h.persistFrameOcr).toHaveBeenCalledTimes(1)
    expect(h.writeFileSync).toHaveBeenCalledWith(expect.stringMatching(/^\/rewind\/a\//), frame)
  })

  it('drops a frame whose account changed before it was written', async () => {
    const info = deferred<{ app: string; title: string; processName: string }>()
    h.windowInfo.mockReturnValueOnce(info.promise)
    setRewindAccount('a')
    const result = ingestRewindFrame(frame, getRewindAccountEpoch())
    setRewindAccount(null)
    setRewindAccount('b')
    info.resolve({ app: 'Notes', title: 'Draft', processName: 'notes' })
    expect(await result).toEqual({ captured: false, reason: 'account-changed' })
    expect(h.writeFileSync).not.toHaveBeenCalled()
  })

  it('drops a frame that arrived under the previous account', async () => {
    setRewindAccount('a')
    const epoch = getRewindAccountEpoch()
    setRewindAccount('b')
    expect(await ingestRewindFrame(frame, epoch)).toEqual({
      captured: false,
      reason: 'account-changed'
    })
    expect(h.writeFileSync).not.toHaveBeenCalled()
  })

  it('drops OCR text that arrives after the account changed', async () => {
    const ocr = deferred<{ ok: boolean; fullText: string; lines: never[] }>()
    h.ocr.mockReturnValueOnce(ocr.promise)
    setRewindAccount('a')
    await ingestRewindFrame(frame, getRewindAccountEpoch())
    setRewindAccount('b')
    ocr.resolve({ ok: true, fullText: 'text', lines: [] })
    await flush()
    expect(h.persistFrameOcr).not.toHaveBeenCalled()
    expect(getCurrentScreen().text).toBe('')
    expect(h.signalRewindOcrPending).toHaveBeenCalled()
  })

  it('forgets the current screen and pauses the stream on sign-out', () => {
    setRewindAccount('a')
    setCurrentScreen('text')
    h.send.mockClear()
    setRewindAccount(null)
    expect(getCurrentScreen().text).toBe('')
    expect(h.send).toHaveBeenCalledWith(
      'rewind:capture-directive',
      expect.objectContaining({ paused: true })
    )
  })

  it('keeps going when the same account is set again', () => {
    setRewindAccount('a')
    setCurrentScreen('text')
    setRewindAccount('a')
    expect(getCurrentScreen().text).toBe('text')
  })
})
