import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import type { LocalConversation, OmiBridgeApi } from '../../shared/types'

const h = vi.hoisted(() => ({
  handlers: new Map<string, (...args: unknown[]) => Promise<void>>(),
  main: {},
  finishErase: vi.fn<(uid: string) => Promise<boolean>>(),
  insert: vi.fn(),
  clearAccountData: vi.fn(async () => {}),
  restoreAccountData: vi.fn(async () => {})
}))
vi.mock('electron', () => ({
  ipcMain: { handle: (name: string, fn: never) => void h.handlers.set(name, fn) },
  ipcRenderer: {
    invoke: (name: string, ...args: unknown[]) => h.handlers.get(name)!({ sender: {} }, ...args)
  },
  contextBridge: {}
}))
vi.mock('@electron-toolkit/preload', () => ({ electronAPI: {} }))
vi.mock('../ipc/kg', () => ({ withKgGraphCleared: (fn: () => unknown) => fn() }))
vi.mock('./accountData', () => ({
  clearAccountData: h.clearAccountData,
  restoreAccountData: h.restoreAccountData,
  isAccountChange: (uid: unknown) => uid !== 'refused'
}))
vi.mock('./eraseHistory', () => ({ finishErase: h.finishErase }))
vi.mock('./heldFile', () => ({ reason: (e: { code?: string }) => e.code ?? 'Error' }))

import { registerRewindAccountHandlers } from './accountIpc'
import {
  getRewindAccount,
  onLocalDataChange,
  setRewindAccount,
  startNewLocalData
} from './rewindAccount'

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
  startNewLocalData()
  registerRewindAccountHandlers(() => h.main as never, h.insert)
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
    await setAccount('a')
    await setAccount(null, {})
    expect(getRewindAccount()).toBe('a')
  })

  it('needs a clearing before another one, and closes the first', async () => {
    await setAccount('a')
    await expect(setAccount('b')).rejects.toThrow('not cleared')
    expect(getRewindAccount()).toBeNull()
    await setAccount('a')
    expect(getRewindAccount()).toBe('a')
    await wipe('a')
    await setAccount('b')
    expect(getRewindAccount()).toBe('b')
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
  // As a window asks: through the real preload script.
  const recording = { id: 'one' } as LocalConversation
  let omi: OmiBridgeApi
  const localDataId = (): Promise<number> => omi.localDataId()
  const save = (startedIn?: number, owner?: string): Promise<void> =>
    omi.insertLocalConversation(recording, startedIn, owner)
  beforeAll(async () => {
    const window = {} as { omi: OmiBridgeApi }
    vi.stubGlobal('window', window)
    await import('../../preload/index')
    omi = window.omi
    vi.unstubAllGlobals()
  })

  it('takes it after an expired session, also when it began before the account was open', async () => {
    let open!: () => void
    h.finishErase.mockReturnValueOnce(new Promise((r) => (open = () => r(false))))
    const opening = setAccount('a')
    const id = await localDataId()
    await save(id, 'a')
    open()
    await opening
    await setAccount(null)
    await save(id, 'a')
    expect(h.insert.mock.calls).toEqual([[recording], [recording]])
    await setAccount('a')
    expect(await localDataId()).toBe(id)
  })

  it('refuses aloud when it is not known to be of that account', async () => {
    await wipe('a')
    const id = await localDataId()
    await expect(save(id, 'a')).rejects.toThrow('not ready')
    await setAccount('a', {})
    await expect(save(id, 'a')).rejects.toThrow('not ready')
    for (const nobody of [null, '']) {
      await expect(save(id, nobody as string)).rejects.toThrow('not ready')
    }
    await setAccount('b')
    await setAccount(null)
    await expect(save(id, 'a')).rejects.toThrow('not ready')
    expect(h.insert).not.toHaveBeenCalled()
  })

  it('is another one from the start of a clearing on, also when that fails', async () => {
    await setAccount('a')
    const id = await localDataId()
    const saveOld = async (): Promise<void> => {
      await save(id, 'a')
      expect(h.insert).not.toHaveBeenCalled()
    }
    h.clearAccountData.mockImplementationOnce(async () => {
      await saveOld()
      throw new Error('in use')
    })
    await expect(wipe('a')).rejects.toThrow()
    vi.setSystemTime(0)
    await saveOld()
    await setAccount('a')
    await saveOld()
    await save(await localDataId(), 'a')
    expect(h.insert).toHaveBeenCalledOnce()
  })

  it('takes it only when both its local data and its account are named', async () => {
    await setAccount('a')
    await expect(save(await localDataId())).rejects.toThrow('not ready')
    await expect(save(undefined, 'a')).rejects.toThrow('not ready')
    await expect(save(null as never, 'a')).rejects.toThrow('not ready')
    expect(h.insert).not.toHaveBeenCalled()
  })

  it('is cleared even when a listener fails', async () => {
    const off = onLocalDataChange(() => {
      throw new Error('card')
    })
    await wipe('a')
    off()
    expect(h.clearAccountData).toHaveBeenCalledOnce()
  })

  it('changes nothing for a save that names none', async () => {
    await wipe('a')
    await save()
    expect(h.insert).toHaveBeenCalledExactlyOnceWith(recording)
  })

  it('does not change on a refused request', async () => {
    await setAccount('a')
    const id = await localDataId()
    await expect(wipe('a', {})).rejects.toThrow('refused')
    expect(await localDataId()).toBe(id)
  })
})
