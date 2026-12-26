import { existsSync, readFileSync, readdirSync, writeFileSync } from 'fs'
import { mkdir, mkdtemp, readdir, rm, symlink, utimes, writeFile } from 'fs/promises'
import { tmpdir } from 'os'
import { dirname, join, sep } from 'path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  userData: '',
  imagePaths: [] as string[],
  heldPaths: [] as string[],
  /** Runs before each file operation; may throw. */
  onFile: (_op: 'write' | 'rename' | 'mkdir' | 'record' | 'note', _path: string): unknown =>
    undefined,
  wipeUserData: vi.fn(async () => {}),
  holdRewindRows: vi.fn<(file: string, ownerDir: string, accountsPrefix: string) => void>(),
  restoreRewindRows:
    vi.fn<
      (file: string, afterId: number, limit: number, dir: string, prefix: string) => number | null
    >(),
  pruneHeldRewindRows: vi.fn(),
  deleteRewindRows: vi.fn(),
  isHeldFileDamaged: vi.fn<(file: string) => boolean>(),
  removeRewindFrame: vi.fn<(root: string, path: string) => Promise<void>>(),
  settings: { retentionDays: 14, captureEnabled: true },
  announceRewindSettings: vi.fn()
}))
vi.mock('electron', () => ({ app: { getPath: () => h.userData } }))
vi.mock('../ipc/db', () => ({
  allRewindImagePaths: () => h.imagePaths,
  wipeUserData: h.wipeUserData,
  holdRewindRows: h.holdRewindRows,
  restoreRewindRows: h.restoreRewindRows,
  pruneHeldRewindRows: h.pruneHeldRewindRows,
  deleteRewindRows: h.deleteRewindRows,
  isHeldFileDamaged: h.isHeldFileDamaged,
  heldRewindImagePaths: () => h.heldPaths
}))
vi.mock('fs', async (original) => {
  const real = await original<typeof import('fs')>()
  const writeFileSync: typeof real.writeFileSync = (path, ...rest) => {
    if (String(path).includes('rewind-erase')) h.onFile('record', String(path))
    return real.writeFileSync(path, ...rest)
  }
  const rmSync: typeof real.rmSync = (path, ...rest) => {
    if (String(path).includes('held-retention')) h.onFile('note', String(path))
    return real.rmSync(path, ...rest)
  }
  return { ...real, writeFileSync, rmSync }
})
vi.mock('fs/promises', async (original) => {
  const real = await original<typeof import('fs/promises')>()
  return {
    ...real,
    writeFile: async (path: string, ...rest: [string, 'utf-8']) => {
      await h.onFile('write', path)
      return real.writeFile(path, ...rest)
    },
    rename: async (from: string, to: string) => {
      await h.onFile('rename', from)
      return real.rename(from, to)
    },
    mkdir: async (path: string, options: { recursive: true }) => {
      await h.onFile('mkdir', path)
      return real.mkdir(path, options)
    }
  }
})
vi.mock('./captureService', () => ({
  getRewindSettings: () => h.settings,
  updateRewindSettings: (next: typeof h.settings) => (h.settings = next),
  announceRewindSettings: h.announceRewindSettings
}))
vi.mock('./frameFile', async (original) => {
  const real = await original<typeof import('./frameFile')>()
  h.removeRewindFrame.mockImplementation(real.removeRewindFrame)
  return { ...real, removeRewindFrame: h.removeRewindFrame }
})

import {
  clearAccountData,
  isAccountChange,
  pruneInactiveRewind,
  restoreAccountData
} from './accountData'
import { emptyRewindTrash, finishErase } from './eraseHistory'
import { hasHeldRewind } from './heldFile'
import { rewindAccountDir, rewindFramePath, rewindRoot } from './paths'
import { setRewindAccount } from './rewindAccount'

const DAY = 24 * 60 * 60 * 1000
const NOW = 1_800_000_000_000

async function put(path: string): Promise<string> {
  await mkdir(dirname(path), { recursive: true })
  await writeFile(path, 'x')
  return path
}
const frame = (uid: string, ts = NOW): Promise<string> => put(rewindFramePath(uid, ts))
const oldLayoutFrame = (ts: number): Promise<string> =>
  put(join(rewindRoot(), '2027-01-01', `${ts}.jpg`))
const heldDb = (uid: string): string => join(rewindAccountDir(uid), 'held.db')
const unreadable = (uid: string): string[] =>
  readdirSync(rewindAccountDir(uid)).filter((n) => n.startsWith('held-unreadable-'))

beforeEach(async () => {
  h.userData = await mkdtemp(join(tmpdir(), 'omi-account-data-'))
  h.imagePaths = []
  h.heldPaths = []
  h.onFile = () => undefined
  h.settings = { retentionDays: 14, captureEnabled: true }
  vi.clearAllMocks()
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  h.wipeUserData.mockResolvedValue(undefined)
  h.holdRewindRows.mockImplementation((file) => void writeSync(file))
  h.restoreRewindRows.mockReturnValue(null)
  h.isHeldFileDamaged.mockReturnValue(false)
})
afterEach(async () => {
  setRewindAccount(null)
  await rm(h.userData, { recursive: true, force: true })
})

function writeSync(file: string): void {
  writeFileSync(file, 'rows')
}
/** The first try and the one after the trash is emptied. */
function rejectWipe(why: string): void {
  h.wipeUserData.mockRejectedValueOnce(new Error(why)).mockRejectedValueOnce(new Error(why))
}
function fail(code: string): never {
  throw Object.assign(new Error(code), { code })
}
const erasePending = (): boolean => existsSync(join(h.userData, 'rewind-erase.json'))
const trash = async (): Promise<string[]> =>
  (await readdir(rewindRoot())).filter((n) => n.startsWith('.trash-'))

describe('sign-out', () => {
  it("erases this account's files and nothing else", async () => {
    const mine = await frame('a')
    const mineOldLayout = await oldLayoutFrame(1)
    const other = await frame('b')
    const unknown = await oldLayoutFrame(2)
    const neighbour = await put(join(h.userData, 'rewind-notes', '1.jpg'))
    const outside = await put(join(h.userData, 'omi.jpg'))
    h.imagePaths = [mine, mineOldLayout, outside, join(rewindRoot(), '..', 'rewind-notes', '1.jpg')]

    await clearAccountData('a', 'sign-out')
    expect(existsSync(mine)).toBe(false)
    await vi.waitFor(() => expect(existsSync(mineOldLayout)).toBe(false))

    expect(h.wipeUserData).toHaveBeenCalledTimes(1)
    expect(h.holdRewindRows).not.toHaveBeenCalled()
    for (const kept of [other, unknown, neighbour, outside]) expect(existsSync(kept)).toBe(true)
    await vi.waitFor(async () =>
      expect((await readdir(rewindRoot())).filter((n) => n.startsWith('.trash-'))).toEqual([])
    )
  })

  it('does not follow a link out of the folder', async () => {
    const outside = await put(join(h.userData, 'outside', '1.jpg'))
    await frame('a')
    const type = process.platform === 'win32' ? 'junction' : 'dir'
    await symlink(dirname(outside), join(rewindAccountDir('a'), '2027-01-02'), type)
    await symlink(dirname(outside), join(rewindRoot(), '2027-01-03'), type)
    h.imagePaths = [join(rewindRoot(), '2027-01-03', '1.jpg')]
    await clearAccountData('a', 'sign-out')
    await emptyRewindTrash()
    expect(existsSync(outside)).toBe(true)
  })

  it('finishes an erase whose rows could not be cleared', async () => {
    const mine = await frame('a')
    h.imagePaths = [mine]
    rejectWipe('locked')
    await expect(clearAccountData('a', 'sign-out')).rejects.toThrow('locked')
    expect(existsSync(mine)).toBe(false)

    expect(await finishErase('a')).toBe(true) // the same account signs in again
    expect(await finishErase('a')).toBe(false)
    expect(h.deleteRewindRows).toHaveBeenCalledTimes(1)
  })

  it('does not keep the rows for later when their erase had failed', async () => {
    h.imagePaths = [await frame('a')]
    rejectWipe('locked')
    await expect(clearAccountData('a', 'sign-out')).rejects.toThrow('locked')
    await clearAccountData('a', 'switch') // another account signs in
    expect(h.holdRewindRows).not.toHaveBeenCalled()
    expect(h.wipeUserData).toHaveBeenCalledTimes(3)
    await finishErase('b')
    expect(h.deleteRewindRows).not.toHaveBeenCalled()
  })

  it('keeps history away from its account until held rows are erased', async () => {
    const mine = await frame('a')
    h.imagePaths = [mine]
    writeSync(heldDb('a'))
    h.isHeldFileDamaged.mockImplementation(() => fail('SQLITE_BUSY'))
    await clearAccountData('a', 'sign-out')
    expect(h.wipeUserData).toHaveBeenCalledTimes(1)
    expect(erasePending()).toBe(true)
    await expect(finishErase('a')).rejects.toThrow()

    await finishErase('b') // another account is not held up, and its rows are left alone
    expect(h.deleteRewindRows).not.toHaveBeenCalled()

    h.isHeldFileDamaged.mockReturnValue(false)
    await finishErase('a')
    await emptyRewindTrash()
    expect([mine, heldDb('a')].map(existsSync)).toEqual([false, false])
    expect(erasePending()).toBe(false)
  })

  it.each([
    ['at all', ['record', 'mkdir', 'write']],
    ['after the first step', ['mkdir']],
    ['but a small record', ['write']]
  ])('deletes at once when a full disk takes nothing %s', async (_name, full) => {
    const files = [await frame('a'), await oldLayoutFrame(1)]
    const other = await frame('b')
    h.imagePaths = files
    h.onFile = (op) => full.includes(op) && fail('ENOSPC')
    h.wipeUserData.mockImplementationOnce(async () => {
      if (full.includes('record')) expect(files.map(existsSync)).toEqual([false, false])
    })
    await clearAccountData('a', 'sign-out')
    await emptyRewindTrash()
    expect([...files, other].map(existsSync)).toEqual([false, false, true])
    expect(await trash()).toEqual([])
    expect(erasePending()).toBe(false)
    expect(await finishErase('a')).toBe(false)
  })

  it('makes room before the wipe when only the record cannot be written', async () => {
    const mine = await frame('a')
    h.imagePaths = [mine]
    h.onFile = (op) => op === 'record' && fail('ENOSPC')
    h.wipeUserData.mockImplementationOnce(async () => expect(await trash()).toEqual([]))
    await clearAccountData('a', 'sign-out')
    expect(existsSync(mine)).toBe(false)
  })

  it('clears the rows once the moved files no longer fill the disk', async () => {
    h.imagePaths = [await frame('a')]
    h.wipeUserData.mockImplementationOnce(async () => {
      expect(await trash()).toHaveLength(1)
      fail('SQLITE_FULL')
    })
    h.wipeUserData.mockImplementationOnce(async () => expect(await trash()).toEqual([]))
    await clearAccountData('a', 'sign-out')
    expect(h.wipeUserData).toHaveBeenCalledTimes(2)
    expect(erasePending()).toBe(false)
  })

  it('keeps one retry waiting, however often an erase fails', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      await frame('a')
      writeSync(heldDb('a'))
      h.isHeldFileDamaged.mockImplementation(() => fail('SQLITE_BUSY'))
      await clearAccountData('a', 'sign-out')
      await expect(finishErase('a')).rejects.toThrow()
      await expect(finishErase('a')).rejects.toThrow()
      expect(vi.getTimerCount()).toBe(1)
      h.isHeldFileDamaged.mockReturnValue(false)
      await finishErase('a')
    } finally {
      vi.useRealTimers()
    }
  })

  it('remembers an erase that could be neither finished nor written down', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] })
    try {
      const mine = await frame('a')
      h.imagePaths = [mine]
      h.onFile = (op) => op === 'record' && fail('EACCES')
      rejectWipe('disk full')
      await expect(clearAccountData('a', 'sign-out')).rejects.toThrow()
      expect(erasePending()).toBe(false)
      expect(h.deleteRewindRows).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(60_000)
      await vi.waitFor(() => expect(h.deleteRewindRows).toHaveBeenCalledTimes(1))
      expect(await finishErase('a')).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it('stays pending while a damaged held file cannot be removed', async () => {
    await frame('a')
    const damaged = await put(join(rewindAccountDir('a'), 'held-unreadable-1.db'))
    h.onFile = (op, path) =>
      op === 'rename' && [rewindAccountDir('a'), damaged].includes(path) && fail('EPERM')
    await clearAccountData('a', 'sign-out')
    expect(erasePending()).toBe(true)
    h.onFile = () => undefined
    await finishErase('a')
    await emptyRewindTrash()
    expect([existsSync(damaged), erasePending()]).toEqual([false, false])
  })

  it('erases later what an interrupted step left behind', async () => {
    const files = [await frame('a'), await oldLayoutFrame(1)]
    h.imagePaths = files
    h.onFile = (op, path) => op === 'write' && path.includes('files.json') && fail('EIO')
    await clearAccountData('a', 'sign-out')
    expect(erasePending()).toBe(true)
    h.onFile = () => undefined
    h.imagePaths = [] // the rows are gone
    await finishErase(null) // the next launch
    await emptyRewindTrash()
    expect(files.map(existsSync)).toEqual([false, false])
    expect(erasePending()).toBe(false)
  })

  it('erases older files that only the rows waiting to be restored name', async () => {
    const older = await oldLayoutFrame(1)
    const other = await frame('b')
    await frame('a')
    writeSync(heldDb('a'))
    h.heldPaths = [older, other]
    await clearAccountData('a', 'sign-out')
    await emptyRewindTrash()
    expect([older, other].map(existsSync)).toEqual([false, true])
  })

  it("leaves another account's file alone when a row names it", async () => {
    const other = await frame('b')
    h.imagePaths = [other]
    await clearAccountData('a', 'sign-out')
    await emptyRewindTrash()
    expect(existsSync(other)).toBe(true)
  })

  it('still clears the rows when nothing can be written down', async () => {
    writeFileSync(rewindRoot(), 'not a folder')
    await mkdir(join(h.userData, 'rewind-erase.json.tmp'))
    h.imagePaths = [join(rewindRoot(), '2027-01-01', '1.jpg')]
    await clearAccountData('a', 'sign-out').catch(() => {})
    expect(h.wipeUserData).toHaveBeenCalledTimes(1)
  })

  it('removes a file that would not move, and moves the rest', async () => {
    const [busy, free] = [await frame('a', NOW), await frame('a', NOW + 1)]
    h.imagePaths = [busy, free]
    const from = rewindAccountDir('a')
    h.onFile = (op, path) => {
      const inUse = [from, dirname(busy), busy].includes(path)
      if (op === 'rename' && inUse) fail('EPERM')
    }
    await clearAccountData('a', 'sign-out')
    await emptyRewindTrash()
    expect([busy, free].map(existsSync)).toEqual([false, false])
    expect(await trash()).toEqual([])
  })

  it('does not empty the trash while it is being filled', async () => {
    const older = await oldLayoutFrame(1)
    h.imagePaths = [older]
    h.onFile = (op, path) => op === 'write' && path.includes('files.json') && emptyRewindTrash()
    await clearAccountData('a', 'sign-out')
    await emptyRewindTrash()
    expect(erasePending()).toBe(false)
    expect(existsSync(older)).toBe(false)
  })

  it('unlinks an account folder or trash that is a link, and nothing behind it', async () => {
    const outside = await put(join(h.userData, 'outside', 'held.db'))
    const deeper = await put(join(h.userData, 'outside', 'account', 'doc.txt'))
    await mkdir(rewindRoot(), { recursive: true })
    const type = process.platform === 'win32' ? 'junction' : 'dir'
    await symlink(dirname(outside), rewindAccountDir('a'), type)
    await symlink(dirname(outside), join(rewindRoot(), '.trash-1'), type)
    await clearAccountData('a', 'sign-out')
    await emptyRewindTrash()
    expect(existsSync(rewindAccountDir('a'))).toBe(false)
    expect([outside, deeper].map(existsSync)).toEqual([true, true])
  })

  it('tries a file that is in use again, and still removes the rest', async () => {
    const [busy, free] = [await oldLayoutFrame(1), await oldLayoutFrame(2)]
    h.imagePaths = [busy, free]
    h.removeRewindFrame.mockImplementationOnce(async () => {
      throw Object.assign(new Error('in use'), { code: 'EBUSY' })
    })
    await clearAccountData('a', 'sign-out')
    await emptyRewindTrash()
    expect([busy, free].map(existsSync)).toEqual([false, false])
    expect((await readdir(rewindRoot())).filter((n) => n.startsWith('.trash-'))).toEqual([])
  })

  it("deletes the account's files even when the list is damaged", async () => {
    const trash = join(rewindRoot(), '.trash-1')
    const file = await put(join(trash, 'account', '2027-01-01', '3.jpg'))
    await writeFile(join(trash, 'files.json'), '[')
    await emptyRewindTrash()
    expect(existsSync(file)).toBe(false)
  })

  it('finishes an interrupted erase at the next launch', async () => {
    const mineOldLayout = await oldLayoutFrame(1)
    const trash = join(rewindRoot(), '.trash-1')
    await put(join(trash, 'account', '2027-01-01', '3.jpg'))
    await writeFile(join(trash, 'files.json'), JSON.stringify([mineOldLayout]))
    await emptyRewindTrash()
    expect(existsSync(trash)).toBe(false)
    expect(existsSync(mineOldLayout)).toBe(false)
  })
})

describe('another account signs in after a session ended', () => {
  it('keeps the rows before the wipe, keeps the files, and restores once', async () => {
    const mine = await frame('a')
    h.imagePaths = [mine]
    await clearAccountData('a', 'switch')
    expect(h.holdRewindRows).toHaveBeenCalledWith(
      heldDb('a'),
      rewindAccountDir('a') + sep,
      join(rewindRoot(), 'account-')
    )
    expect(h.holdRewindRows.mock.invocationCallOrder[0]).toBeLessThan(
      h.wipeUserData.mock.invocationCallOrder[0]
    )
    expect(existsSync(mine)).toBe(true)

    await restoreAccountData('b')
    expect(h.restoreRewindRows).not.toHaveBeenCalled()
    await restoreAccountData('a')
    expect(h.restoreRewindRows).toHaveBeenCalledWith(
      heldDb('a'),
      0,
      expect.any(Number),
      rewindAccountDir('a') + sep,
      join(rewindRoot(), 'account-')
    )
    expect(hasHeldRewind('a')).toBe(false)
    expect(existsSync(mine)).toBe(true)
  })

  it('wipes nothing when the rows cannot be kept', async () => {
    h.imagePaths = [await frame('a')]
    h.holdRewindRows.mockImplementation(() => {
      throw new Error('disk full')
    })
    await expect(clearAccountData('a', 'switch')).rejects.toThrow('disk full')
    expect(h.wipeUserData).not.toHaveBeenCalled()
  })

  it('sets a damaged file aside, and only a damaged one', async () => {
    h.imagePaths = [await frame('a')]
    writeSync(heldDb('a'))
    h.isHeldFileDamaged.mockReturnValueOnce(true)
    await clearAccountData('a', 'switch')
    expect(unreadable('a')).toHaveLength(1)
    expect(existsSync(heldDb('a'))).toBe(true)

    h.isHeldFileDamaged.mockImplementationOnce(() => {
      throw new Error('in use')
    })
    await expect(clearAccountData('a', 'switch')).rejects.toThrow('in use')
    expect(unreadable('a')).toHaveLength(1)
    expect(h.wipeUserData).toHaveBeenCalledTimes(1)
  })

  it('restores in steps, and stops when the account changes', async () => {
    h.imagePaths = [await frame('a')]
    h.settings.retentionDays = 30
    await clearAccountData('a', 'switch')
    h.settings = { ...h.settings, retentionDays: 1 } // the next account's choice
    h.restoreRewindRows.mockReturnValueOnce(200).mockImplementationOnce(() => {
      setRewindAccount('b')
      return 400
    })
    setRewindAccount('a')
    await restoreAccountData('a')
    expect(h.restoreRewindRows.mock.calls.map((c) => c[1])).toEqual([0, 200])
    expect(hasHeldRewind('a')).toBe(true)
    expect(h.settings).toEqual({ retentionDays: 30, captureEnabled: true })
  })

  it("applies the owner's setting once, even when the rows are damaged", async () => {
    h.imagePaths = [await frame('a')]
    h.settings.retentionDays = 30
    await clearAccountData('a', 'switch')
    h.isHeldFileDamaged.mockReturnValue(true)
    await restoreAccountData('a')
    expect(h.settings.retentionDays).toBe(30)
    expect(h.announceRewindSettings).toHaveBeenCalledTimes(1)
    expect(h.restoreRewindRows).not.toHaveBeenCalled()
    h.settings = { ...h.settings, retentionDays: 90 } // changed by the owner later
    await restoreAccountData('a')
    expect(h.settings.retentionDays).toBe(90)
    const old = await frame('a', NOW - 60 * DAY)
    await pruneInactiveRewind(NOW)
    expect(existsSync(old)).toBe(true)
  })

  it("never puts the owner's old setting over a newer one", async () => {
    const setDays = (retentionDays: number): unknown =>
      (h.settings = { ...h.settings, retentionDays })
    h.imagePaths = [await frame('a')]
    await clearAccountData('a', 'switch')
    setDays(1) // the next account's choice
    h.onFile = (op) => op === 'note' && fail('EBUSY')
    await expect(restoreAccountData('a')).rejects.toThrow()
    expect(h.settings.retentionDays).toBe(14) // back at once, before anything is pruned
    setDays(90) // the owner's own choice
    await expect(restoreAccountData('a')).rejects.toThrow()
    expect(h.settings.retentionDays).toBe(90)

    await clearAccountData('a', 'switch')
    setDays(1)
    h.onFile = () => undefined
    await restoreAccountData('a')
    expect(h.settings.retentionDays).toBe(90)
  })

  it("notes the owner's setting again only after they had it back", async () => {
    const note = (): unknown =>
      JSON.parse(readFileSync(join(rewindAccountDir('a'), 'held-retention.json'), 'utf-8'))
    h.imagePaths = [await frame('a')]
    await clearAccountData('a', 'switch')
    h.settings = { ...h.settings, retentionDays: 60 } // the next account's choice
    h.imagePaths = []
    await clearAccountData('a', 'switch')
    expect(note()).toEqual({ retentionDays: 14 })

    h.restoreRewindRows.mockImplementationOnce(() => fail('SQLITE_BUSY'))
    await expect(restoreAccountData('a')).rejects.toThrow()
    h.settings = { ...h.settings, retentionDays: 60 } // the owner's own choice
    await clearAccountData('a', 'switch')
    expect(note()).toEqual({ retentionDays: 60 })
    expect(h.holdRewindRows).toHaveBeenCalledTimes(1)
  })

  it('keeps the held rows when they cannot be restored', async () => {
    h.imagePaths = [await frame('a')]
    await clearAccountData('a', 'switch')
    h.restoreRewindRows.mockImplementationOnce(() => {
      throw new Error('locked')
    })
    await expect(restoreAccountData('a')).rejects.toThrow('locked')
    expect(hasHeldRewind('a')).toBe(true)
  })
})

describe('requests', () => {
  it('must name the account Rewind is working for', () => {
    setRewindAccount('a')
    expect(isAccountChange('a', 'sign-out')).toBe(true)
    expect(isAccountChange('a', 'switch')).toBe(true)
    expect(isAccountChange(null, 'sign-out')).toBe(true)
    expect(isAccountChange('b', 'sign-out')).toBe(false)
    expect(isAccountChange(null, 'switch')).toBe(false)
    expect(isAccountChange('a', 'other')).toBe(false)
    expect(isAccountChange({}, 'sign-out')).toBe(false)
    setRewindAccount(null)
    expect(isAccountChange('b', 'switch')).toBe(true)
  })
})

describe('retention for accounts that are not signed in', () => {
  it("uses the owner's setting, not the next account's", async () => {
    h.settings.retentionDays = 30
    const recent = await frame('a', NOW - 20 * DAY)
    const old = await frame('a', NOW - 31 * DAY)
    h.imagePaths = [recent, old]
    await clearAccountData('a', 'switch')
    const oldLayout = await oldLayoutFrame(NOW - 20 * DAY)
    const active = await frame('b', NOW - 20 * DAY)
    setRewindAccount('b')

    h.settings = { ...h.settings, retentionDays: 1 }
    await pruneInactiveRewind(NOW)

    expect(existsSync(recent)).toBe(true)
    expect(existsSync(old)).toBe(false)
    expect(existsSync(oldLayout)).toBe(true)
    expect(existsSync(active)).toBe(true) // pruned by row, not here
    expect(h.pruneHeldRewindRows).toHaveBeenCalledWith(heldDb('a'), NOW - 30 * DAY)
  })

  it('covers the signed-in account while its rows are not all back', async () => {
    h.imagePaths = [await frame('a', NOW)]
    const old = await frame('a', NOW - 15 * DAY)
    await clearAccountData('a', 'switch')
    const damaged = await put(join(rewindAccountDir('a'), 'held-unreadable-1.db'))
    await utimes(damaged, 1, 1)
    setRewindAccount('a')
    await pruneInactiveRewind(NOW)
    expect(existsSync(old)).toBe(false)
    expect(existsSync(h.imagePaths[0])).toBe(true)
    expect(existsSync(damaged)).toBe(false)
    expect(h.pruneHeldRewindRows).toHaveBeenCalledWith(heldDb('a'), NOW - 14 * DAY)
  })

  it('starts over with the right setting when the owner returns on the way', async () => {
    const mine = await frame('a', NOW - 20 * DAY)
    h.imagePaths = [mine]
    h.settings.retentionDays = 30
    await clearAccountData('a', 'switch')
    h.settings = { ...h.settings, retentionDays: 1 }
    setRewindAccount('b')
    // Another waiting account sorts first in the pass; the owner returns meanwhile.
    writeSync(await put(join(rewindRoot(), `account-${'0'.repeat(32)}`, 'held.db')))
    h.pruneHeldRewindRows.mockImplementationOnce(() => {
      setRewindAccount('a')
      void restoreAccountData('a')
    })
    await pruneInactiveRewind(NOW)
    expect(existsSync(mine)).toBe(true)
  })

  it('does not follow a link', async () => {
    const outside = await put(join(h.userData, 'outside', `${NOW - 99 * DAY}.jpg`))
    await frame('a')
    const type = process.platform === 'win32' ? 'junction' : 'dir'
    await symlink(dirname(outside), join(rewindAccountDir('a'), '2026-01-02'), type)
    await symlink(dirname(outside), join(rewindRoot(), '2026-01-03'), type)
    await pruneInactiveRewind(NOW)
    expect(existsSync(outside)).toBe(true)
  })

  it('prunes old day dirs without a known owner by age', async () => {
    const old = await oldLayoutFrame(NOW - 15 * DAY)
    const other = await put(join(rewindRoot(), '2027-01-01', 'notes.txt'))
    await pruneInactiveRewind(NOW)
    expect(existsSync(old)).toBe(false)
    expect(existsSync(other)).toBe(true)
  })
})
