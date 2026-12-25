// IPC for chat-privacy toggles that live in main's app settings.
//
// Currently just "Screen Sharing in Chat" (chatScreenshotSharingEnabled) — the
// consent gate for sending screen text or pictures with chat, voice and dictation
// (see agentKernel/screenSharingPolicy.ts and ipc/screen.ts).
// Mirrors the meeting:getSettings / meeting:setSettings shape: read/write a single
// persisted flag, returning the sanitized value so the renderer stays in sync with
// what was actually stored.

import { BrowserWindow, ipcMain } from 'electron'
import { getAgentRuntimeKernel } from '../agentKernel/controlPlane'
import { getAppSettings, onAppSettingsChanged, setAppSettings } from '../appSettings'

/** Switched off: chats, agents and the voice call drop what they already read off the
 *  screen. Whoever writes the setting, this runs. */
function forgetScreenDataOnSwitchOff(): void {
  let wasSharing = getAppSettings().chatScreenshotSharingEnabled
  onAppSettingsChanged(({ chatScreenshotSharingEnabled: sharing }) => {
    const switchedOff = wasSharing && !sharing
    wasSharing = sharing
    if (!switchedOff) return
    for (const win of BrowserWindow.getAllWindows()) {
      if (!win.isDestroyed()) win.webContents.send('chat:screenSharingOff')
    }
    getAgentRuntimeKernel().forgetSharedScreenData()
  })
}

export function registerChatPrivacyHandlers(): void {
  forgetScreenDataOnSwitchOff()
  ipcMain.handle(
    'chat:getScreenshotSharing',
    async () => getAppSettings().chatScreenshotSharingEnabled
  )
  ipcMain.handle(
    'chat:setScreenshotSharing',
    async (_e, enabled: boolean) =>
      setAppSettings({ chatScreenshotSharingEnabled: enabled === true })
        .chatScreenshotSharingEnabled
  )
}
