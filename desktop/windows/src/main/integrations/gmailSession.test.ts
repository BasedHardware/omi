import { beforeEach, describe, expect, it, vi } from 'vitest'

const state = vi.hoisted(() => ({
  windows: [] as { open: boolean; focused: number; destroy: () => void }[],
  cleared: [] as number[]
}))

vi.mock('../contextMenu', () => ({ installContextMenu: vi.fn() }))
vi.mock('electron', () => {
  class BrowserWindow {
    static getFocusedWindow = (): null => null
    static getAllWindows = (): never[] => []
    open = true
    focused = 0
    webContents = { setUserAgent: vi.fn(), on: vi.fn() }
    once = vi.fn()
    loadURL = vi.fn(async () => {})
    private closed: (() => void)[] = []
    constructor() {
      state.windows.push(this)
    }
    on(event: string, fn: () => void): void {
      if (event === 'closed') this.closed.push(fn)
    }
    isDestroyed = (): boolean => !this.open
    focus = (): void => void this.focused++
    destroy = (): void => {
      this.open = false
      this.closed.forEach((fn) => fn())
    }
  }
  const openWindows = (): number => state.windows.filter((w) => w.open).length
  const ses = {
    cookies: { get: async () => [], flushStore: async () => {} },
    clearStorageData: async () => void state.cleared.push(openWindows()),
    clearCache: async () => {}
  }
  return { BrowserWindow, net: {}, session: { fromPartition: () => ses } }
})

import { gmailSessionConnect, gmailSessionDisconnect } from './gmailSession'

beforeEach(async () => {
  await gmailSessionDisconnect()
  state.windows = []
  state.cleared = []
})

describe('the Gmail sign-in window', () => {
  it('is reused when Connect is pressed again', async () => {
    const first = gmailSessionConnect()
    const second = gmailSessionConnect()
    expect(state.windows).toHaveLength(1)
    expect(state.windows[0].focused).toBe(1)
    state.windows[0].destroy()
    expect(await first).toMatchObject({ connected: false })
    expect(await second).toMatchObject({ connected: false })
    void gmailSessionConnect()
    expect(state.windows).toHaveLength(2)
  })

  it('is gone before a disconnect clears the session, which it does twice', async () => {
    const pending = gmailSessionConnect()
    void gmailSessionConnect()
    await gmailSessionDisconnect()
    expect(state.cleared).toEqual([0, 0])
    expect(await pending).toMatchObject({ connected: false })
  })
})
