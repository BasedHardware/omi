// The audio bridge must observe the renderer that actually requested the hold.
import { EventEmitter } from 'node:events'
import { expect, it, vi } from 'vitest'
import { registerAudioMuteHandlers } from './audioMute'

const { ipc, mute, restore, powerMonitor, fromWebContents } = vi.hoisted(() => ({
  ipc: vi.fn(),
  mute: vi.fn(),
  restore: vi.fn(),
  powerMonitor: { on: vi.fn() },
  fromWebContents: vi.fn()
}))
vi.mock('electron', () => ({ powerMonitor, ipcMain: { on: ipc }, BrowserWindow: { fromWebContents } }))
vi.mock('../audio/systemAudioMute', () => ({
  systemAudioMuteBridge: { muteSystemAudio: mute, restoreSystemAudio: restore }
}))

it('passes the sending window to the mute bridge', () => {
  registerAudioMuteHandlers()
  const sender = new EventEmitter()
  const bar = new EventEmitter()
  fromWebContents.mockReturnValue(bar)
  const handler = ipc.mock.calls.find(([channel]) => channel === 'audio:muteSystemAudio')![1]
  handler({ sender })
  expect(fromWebContents).toHaveBeenCalledWith(sender)
  expect(mute).toHaveBeenCalledWith(sender, bar)
})

it.each(['lock-screen', 'suspend'])('restores audio on %s without a renderer key-up', (event) => {
  powerMonitor.on.mockClear()
  restore.mockClear()
  registerAudioMuteHandlers()
  const handler = powerMonitor.on.mock.calls.find(([name]) => name === event)?.[1]
  handler?.()
  expect(restore).toHaveBeenCalledOnce()
})
