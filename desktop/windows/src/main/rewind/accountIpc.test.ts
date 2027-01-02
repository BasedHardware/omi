import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  handlers: new Map<string, (...args: unknown[]) => Promise<void>>(),
  main: {},
  restoreKeptRecordings: vi.fn(),
  finishErase: vi.fn<(uid: string) => Promise<boolean>>(),
  clearAccountData: vi.fn(async () => {}),
  restoreAccountData: vi.fn(async () => {})
}))
vi.mock('electron', () => ({
  ipcMain: { handle: (name: string, fn: never) => void h.handlers.set(name, fn) }
}))
vi.mock('../ipc/db', () => ({ restoreKeptRecordings: h.restoreKeptRecordings }))
vi.mock('../ipc/kg', () => ({ withKgGraphCleared: (fn: () => unknown) => fn() }))
vi.mock('./accountData', () => ({
  clearAccountData: h.clearAccountData,
  restoreAccountData: h.restoreAccountData,
  isAccountChange: (uid: unknown) => uid !== 'refused'
}))
vi.mock('./eraseHistory', () => ({ finishErase: h.finishErase }))
vi.mock('./heldFile', () => ({ reason: (e: { code?: string }) => e.code ?? 'Error' }))

import { registerRewindAccountHandlers } from './accountIpc'
import { getRewindAccount, setRewindAccount } from './rewindAccount'

const setAccount = (uid: string | null, sender: object = h.main): Promise<void> =>
  h.handlers.get('rewind:setAccount')!({ sender }, uid)
const wipe = (uid: string | null, sender: object = h.main): Promise<void> =>
  h.handlers.get('db:wipeUserData')!({ sender }, uid, 'sign-out')

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  h.finishErase.mockResolvedValue(false)
  setRewindAccount(null)
  registerRewindAccountHandlers(() => h.main as never)
})
afterEach(() => vi.useRealTimers())

describe('opening an account', () => {
  it('finishes an earlier erase first, then restores', async () => {
    h.finishErase.mockImplementation(async () => {
      expect(getRewindAccount()).toBeNull()
      return true
    })
    await setAccount('a')
    expect(getRewindAccount()).toBe('a')
    expect(h.restoreAccountData).toHaveBeenCalledExactlyOnceWith('a')
    await setAccount('a')
    expect(h.restoreAccountData).toHaveBeenCalledTimes(1)
  })

  it('stays closed until the erase is finished', async () => {
    h.finishErase.mockRejectedValueOnce(new Error('in use'))
    await setAccount('a')
    expect(getRewindAccount()).toBeNull()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(getRewindAccount()).toBe('a')
  })

  it('tries a failed restore again, for as long as the account stays', async () => {
    h.restoreAccountData.mockRejectedValue(new Error('in use'))
    await setAccount('a')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(h.restoreAccountData).toHaveBeenCalledTimes(2)
    await setAccount(null)
    await vi.advanceTimersByTimeAsync(120_000)
    expect(h.restoreAccountData).toHaveBeenCalledTimes(2)
    h.restoreAccountData.mockResolvedValue(undefined)
  })

  it('gives way to a newer change', async () => {
    let done!: () => void
    h.finishErase.mockReturnValueOnce(new Promise((r) => (done = () => r(false))))
    const opening = setAccount('a')
    await setAccount(null)
    done()
    await opening
    expect(getRewindAccount()).toBeNull()
    expect(h.restoreAccountData).not.toHaveBeenCalled()
  })

  it('is for the main window only', async () => {
    await setAccount('a', {})
    expect(getRewindAccount()).toBeNull()
  })
})

describe('leaving an account', () => {
  it('stops Rewind first and names the account, even when the request does not', async () => {
    await setAccount('a')
    h.clearAccountData.mockImplementationOnce(async () => {
      expect(getRewindAccount()).toBeNull()
    })
    await wipe(null)
    expect(h.clearAccountData).toHaveBeenCalledWith('a', 'sign-out')
  })

  it('reports a failure without the path in it', async () => {
    const error = Object.assign(new Error("EPERM: '/Users/somebody/rewind'"), { code: 'EPERM' })
    h.clearAccountData.mockRejectedValueOnce(error)
    await expect(wipe('a')).rejects.toThrow(/^EPERM$/)
  })

  it('refuses another window and a request that does not fit', async () => {
    await expect(wipe('a', {})).rejects.toThrow('refused')
    await expect(wipe('refused')).rejects.toThrow('refused')
    expect(h.clearAccountData).not.toHaveBeenCalled()
  })
})
