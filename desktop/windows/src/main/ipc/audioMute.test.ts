// The audio bridge must observe the renderer that actually requested the hold.
import { EventEmitter } from 'node:events'
import { expect, it, vi } from 'vitest'
import { registerAudioMuteHandlers } from './audioMute'

const { ipc, mute, fromWebContents } = vi.hoisted(() => ({
  ipc: vi.fn(),
  mute: vi.fn(),
  fromWebContents: vi.fn()
}))
vi.mock('electron', () => ({ ipcMain: { on: ipc }, BrowserWindow: { fromWebContents } }))
vi.mock('../audio/systemAudioMute', () => ({ systemAudioMuteBridge: { muteSystemAudio: mute } }))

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
