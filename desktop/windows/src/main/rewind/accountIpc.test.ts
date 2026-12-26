import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  handlers: new Map<string, (...args: unknown[]) => Promise<void>>(),
  main: {},
  finishErase: vi.fn<(uid: string) => Promise<boolean>>(),
  clearAccountData: vi.fn(async () => {}),
  restoreAccountData: vi.fn(async () => {})
}))
vi.mock('electron', () => ({
  ipcMain: { handle: (name: string, fn: never) => void h.handlers.set(name, fn) }
}))
vi.mock('../ipc/kg', () => ({ withKgGraphCleared: (fn: () => unknown) => fn() }))
vi.mock('./accountData', () => ({
  clearAccountData: h.clearAccountData,
  restoreAccountData: h.restoreAccountData,
  isAccountChange: (uid: unknown) => uid !== 'refused'
}))
vi.mock('./eraseHistory', () => ({ finishErase: h.finishErase }))
vi.mock('./heldFile', () => ({ reason: (e: { code?: string }) => e.code ?? 'Error' }))

import { registerRewindAccountHandlers } from './accountIpc'
import { getRewindAccount, isPresentLocalData, setRewindAccount } from './rewindAccount'

const setAccount = (uid: string | null, sender: object = h.main): Promise<void> =>
  h.handlers.get('rewind:setAccount')!({ sender }, uid)
const wipe = (uid: string | null, sender: object = h.main): Promise<void> =>
  h.handlers.get('db:wipeUserData')!({ sender }, uid, 'sign-out')
const localDataId = (uid: string | null): Promise<unknown> =>
  h.handlers.get('db:localDataId')!({ sender: {} }, uid)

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

describe('local data a recording belongs to', () => {
  it('is named only for the account that is working', async () => {
    expect(await localDataId('a')).toBeNull()
    await setAccount('a')
    expect(await localDataId('b')).toBeNull()
    expect(await localDataId(null)).toBeNull()
    expect(await localDataId('a')).toEqual(expect.any(Number))
  })

  it('stays the same after an expired session and the same sign-in', async () => {
    await setAccount('a')
    const id = (await localDataId('a')) as number
    await setAccount(null)
    expect(isPresentLocalData(id)).toBe(true)
    await setAccount('a')
    expect(isPresentLocalData(id)).toBe(true)
    expect(await localDataId('a')).toBe(id)
  })

  it('is another one from the start of a clearing on, also when that fails', async () => {
    await setAccount('a')
    const id = (await localDataId('a')) as number
    h.clearAccountData.mockImplementationOnce(async () => {
      expect(isPresentLocalData(id)).toBe(false)
      throw new Error('in use')
    })
    await expect(wipe('a')).rejects.toThrow()
    vi.setSystemTime(0)
    expect(isPresentLocalData(id)).toBe(false)
    await setAccount('b')
    expect(isPresentLocalData(id)).toBe(false)
    expect(isPresentLocalData((await localDataId('b')) as number)).toBe(true)
  })

  it('changes nothing for a save that names none', () => {
    expect(isPresentLocalData(undefined)).toBe(true)
  })

  it('does not change on a refused request', async () => {
    await setAccount('a')
    const id = (await localDataId('a')) as number
    await expect(wipe('a', {})).rejects.toThrow('refused')
    expect(isPresentLocalData(id)).toBe(true)
  })
})
