import { ipcMain, powerMonitor } from 'electron'
import { systemAudioMuteBridge } from '../audio/systemAudioMute'

// PTT system-audio mute IPC (Track 2 A4). Fire-and-forget `send` channels — never
// `invoke` — so the renderer's push-to-talk path is never awaited and a slow or
// absent helper can never delay a hold. The renderer gates the mute CALL on the
// pttMuteSystemAudio pref; restore is always sent (unconditional, macOS-faithful).
export function registerAudioMuteHandlers(): void {
  ipcMain.on('audio:muteSystemAudio', (event) => {
    // The sender becomes the mute's owner: main releases the mute itself if
    // this renderer is lost mid-hold (SystemAudioMuteBridge.claimOwnership).
    void systemAudioMuteBridge.muteSystemAudio(event.sender)
  })
  ipcMain.on('audio:restoreSystemAudio', () => {
    void systemAudioMuteBridge.restoreSystemAudio()
  })
  // A PTT hold in flight when the session locks or the machine suspends never
  // sees its key-up (index.ts ends the summon hold for the same reason), so the
  // teardown that sends the restore may never run. Send it from main instead —
  // restore is unconditional and idempotent.
  powerMonitor.on('lock-screen', () => void systemAudioMuteBridge.restoreSystemAudio())
  powerMonitor.on('suspend', () => void systemAudioMuteBridge.restoreSystemAudio())
}
