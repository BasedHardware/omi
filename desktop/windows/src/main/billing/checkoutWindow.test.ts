// Check the shown receipt independently of the outcome that resolves at close.
import { EventEmitter } from 'node:events'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { openCheckoutWindow } from './checkoutWindow'

const windows = vi.hoisted(() => ({ current: undefined as EventEmitter | undefined }))

vi.mock('../contextMenu', () => ({ installContextMenu: vi.fn() }))
vi.mock('electron', () => ({
  BrowserWindow: class extends EventEmitter {
    static getFocusedWindow = () => null
    static getAllWindows = () => []
    webContents = new EventEmitter()
    show = vi.fn()
    loadURL = vi.fn(async () => {})
    isDestroyed = () => false
    destroy = vi.fn()
    constructor() {
      super()
      windows.current = this
    }
  }
}))

describe('checkout window presentation', () => {
  beforeEach(() => { windows.current = undefined })

  it('signals once when the window is shown, before the flow ends', async () => {
    const shown = vi.fn()
    const result = openCheckoutWindow('https://checkout.stripe.test/session', shown)
    expect(shown).not.toHaveBeenCalled()
    windows.current!.emit('ready-to-show')
    windows.current!.emit('ready-to-show')
    expect(shown).toHaveBeenCalledTimes(1)
    windows.current!.emit('closed')
    expect(await result).toBe('closed')
  })

  it('does not signal for a URL refused before a window exists', async () => {
    const shown = vi.fn()
    await expect(openCheckoutWindow('http://checkout.stripe.test/session', shown)).rejects.toThrow()
    expect(windows.current).toBeUndefined()
    expect(shown).not.toHaveBeenCalled()
  })

  it('does not signal for a window closed before it was shown', async () => {
    const shown = vi.fn()
    const result = openCheckoutWindow('https://checkout.stripe.test/session', shown)
    windows.current!.emit('closed')
    windows.current!.emit('ready-to-show')
    expect(await result).toBe('closed')
    expect(shown).not.toHaveBeenCalled()
  })
})
