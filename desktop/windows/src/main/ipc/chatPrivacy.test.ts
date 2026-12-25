import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  settings: { chatScreenshotSharingEnabled: true, other: 0 },
  listeners: [] as ((s: unknown) => void)[],
  forget: vi.fn(),
  send: vi.fn(),
  handlers: new Map<string, (...args: unknown[]) => unknown>()
}))
vi.mock('electron', () => ({
  ipcMain: { handle: (name: string, fn: never) => h.handlers.set(name, fn) },
  BrowserWindow: {
    getAllWindows: () => [
      { isDestroyed: () => false, webContents: { send: h.send } },
      { isDestroyed: () => true, webContents: { send: h.send } }
    ]
  }
}))
vi.mock('../agentKernel/controlPlane', () => ({
  getAgentRuntimeKernel: () => ({ forgetSharedScreenData: h.forget })
}))
vi.mock('../appSettings', () => ({
  getAppSettings: () => h.settings,
  onAppSettingsChanged: (fn: never) => h.listeners.push(fn),
  setAppSettings: (patch: object) => {
    h.settings = { ...h.settings, ...patch }
    h.listeners.forEach((fn) => fn(h.settings))
    return h.settings
  }
}))

import { setAppSettings } from '../appSettings'
import { registerChatPrivacyHandlers } from './chatPrivacy'

const set = (on: boolean): unknown => h.handlers.get('chat:setScreenshotSharing')!({}, on)

beforeEach(() => {
  vi.clearAllMocks()
  h.listeners = []
  h.settings = { chatScreenshotSharingEnabled: true, other: 0 }
  registerChatPrivacyHandlers()
})

describe('switching "Screen Sharing in Chat" off', () => {
  it('resets the sessions that saw the screen and tells the voice call, once', async () => {
    expect(await set(false)).toBe(false)
    expect(h.forget).toHaveBeenCalledTimes(1)
    expect(h.send.mock.calls).toEqual([['chat:screenSharingOff']])
    await set(false)
    setAppSettings({ other: 1 } as never)
    expect(h.forget).toHaveBeenCalledTimes(1)
  })

  it('does nothing when it goes on or another setting changes', async () => {
    setAppSettings({ other: 1 } as never)
    await set(true)
    expect(h.forget).not.toHaveBeenCalled()
    expect(h.send).not.toHaveBeenCalled()
  })
})
