// PTT system-audio mute IPC. Two load-bearing properties:
//   * the renderer that asks for the mute becomes its owner, so main can release
//     the mute when that renderer is lost mid-hold;
//   * lock and suspend restore from main: a hold across either never sees its
//     key-up, so the renderer's teardown — and the restore it sends — may never
//     run, and the user's speakers would stay muted.
// Hermetic: electron and the bridge are mocked.

import { describe, expect, it, vi } from 'vitest'

const handlers = new Map<string, (event: { sender: symbol }) => void>()
const powerListeners = new Map<string, () => void>()
const muteMock = vi.fn()
const restoreMock = vi.fn()

vi.mock('electron', () => ({
  ipcMain: {
    on: (channel: string, handler: (event: { sender: symbol }) => void) => {
      handlers.set(channel, handler)
    }
  },
  powerMonitor: {
    on: (event: string, listener: () => void) => {
      powerListeners.set(event, listener)
    }
  }
}))
vi.mock('../audio/systemAudioMute', () => ({
  systemAudioMuteBridge: {
    muteSystemAudio: (...a: unknown[]) => muteMock(...a),
    restoreSystemAudio: () => restoreMock()
  }
}))

import { registerAudioMuteHandlers } from './audioMute'

describe('audio mute IPC', () => {
  it('makes the requesting renderer the owner of the mute', () => {
    registerAudioMuteHandlers()
    const sender = Symbol('renderer')

    handlers.get('audio:muteSystemAudio')?.({ sender })

    expect(muteMock).toHaveBeenCalledWith(sender)
  })

  it('restores on lock-screen and suspend without waiting for the renderer', () => {
    registerAudioMuteHandlers()

    powerListeners.get('lock-screen')?.()
    powerListeners.get('suspend')?.()

    expect(restoreMock).toHaveBeenCalledTimes(2)
  })
})
