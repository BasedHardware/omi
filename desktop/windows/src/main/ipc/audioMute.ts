import { BrowserWindow, ipcMain, powerMonitor } from 'electron'
import { systemAudioMuteBridge } from '../audio/systemAudioMute'

// PTT system-audio mute IPC (Track 2 A4). Fire-and-forget `send` channels — never
// `invoke` — so the renderer's push-to-talk path is never awaited and a slow or
// absent helper can never delay a hold. The renderer gates the mute CALL on the
// pttMuteSystemAudio pref; restore is always sent (unconditional, macOS-faithful).
export function registerAudioMuteHandlers(): void {
  ipcMain.on('audio:muteSystemAudio', (event) => {
    void systemAudioMuteBridge.muteSystemAudio(
      event.sender,
      BrowserWindow.fromWebContents(event.sender)
    )
  })
  const restore = (): void => {
    void systemAudioMuteBridge.restoreSystemAudio()
  }
  ipcMain.on('audio:restoreSystemAudio', restore)
  // Focused Space holds bypass the global summon shortcut. Lock or sleep can
  // swallow key-up before the renderer can send its own restore.
  powerMonitor.on('lock-screen', restore)
  powerMonitor.on('suspend', restore)
}
