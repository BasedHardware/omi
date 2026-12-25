import { existsSync, readdirSync, writeFileSync } from 'fs'
import { mkdir, mkdtemp, readdir, rm, symlink, utimes, writeFile } from 'fs/promises'
import { tmpdir } from 'os'
import { dirname, join, sep } from 'path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  userData: '',
  imagePaths: [] as string[],
  wipeUserData: vi.fn(async () => {}),
  holdRewindRows: vi.fn<(file: string, ownerDir: string, accountsPrefix: string) => void>(),
  restoreRewindRows: vi.fn<(file: string, afterId: number, limit: number) => number | null>(),
  pruneHeldRewindRows: vi.fn(),
  deleteRewindRows: vi.fn(),
  isHeldFileDamaged: vi.fn<(file: string) => boolean>(),
  removeRewindFrame: vi.fn<(root: string, path: string) => Promise<void>>(),
  settings: { retentionDays: 14, captureEnabled: true }
}))
vi.mock('electron', () => ({ app: { getPath: () => h.userData } }))
vi.mock('../ipc/db', () => ({
  allRewindImagePaths: () => h.imagePaths,
  wipeUserData: h.wipeUserData,
  holdRewindRows: h.holdRewindRows,
  restoreRewindRows: h.restoreRewindRows,
  pruneHeldRewindRows: h.pruneHeldRewindRows,
  deleteRewindRows: h.deleteRewindRows,
  isHeldFileDamaged: h.isHeldFileDamaged
}))
vi.mock('./captureService', () => ({
  getRewindSettings: () => h.settings,
  updateRewindSettings: (next: typeof h.settings) => (h.settings = next)
}))
vi.mock('./frameFile', async (original) => {
  const real = await original<typeof import('./frameFile')>()
  h.removeRewindFrame.mockImplementation(real.removeRewindFrame)
  return { ...real, removeRewindFrame: h.removeRewindFrame }
})

import {
  clearAccountData,
  emptyRewindTrash,
  finishPendingErase,
  hasHeldRewind,
  isAccountChange,
  pruneInactiveRewind,
  restoreAccountData
} from './accountData'
import { mayReadRewindPath, rewindAccountDir, rewindFramePath, rewindRoot } from './paths'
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
    h.wipeUserData.mockRejectedValueOnce(new Error('locked'))
    await expect(clearAccountData('a', 'sign-out')).rejects.toThrow('locked')
    expect(existsSync(mine)).toBe(false)

    finishPendingErase() // the same account signs in again
    expect(h.deleteRewindRows).toHaveBeenCalledTimes(1)
    finishPendingErase()
    expect(h.deleteRewindRows).toHaveBeenCalledTimes(1)
  })

  it('does not keep the rows for later when their erase had failed', async () => {
    h.imagePaths = [await frame('a')]
    h.wipeUserData.mockRejectedValueOnce(new Error('locked'))
    await expect(clearAccountData('a', 'sign-out')).rejects.toThrow('locked')
    await clearAccountData('a', 'switch') // another account signs in
    expect(h.holdRewindRows).not.toHaveBeenCalled()
    expect(h.wipeUserData).toHaveBeenCalledTimes(2)
    finishPendingErase()
    expect(h.deleteRewindRows).not.toHaveBeenCalled()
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
    expect(h.restoreRewindRows).toHaveBeenCalledWith(heldDb('a'), 0, expect.any(Number))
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

  it("may read this account's images and the older shared ones", () => {
    const path = (uid: string): string => rewindFramePath(uid, NOW)
    expect(mayReadRewindPath('a', path('a'))).toBe(true)
    expect(mayReadRewindPath('a', path('b'))).toBe(false)
    expect(mayReadRewindPath('a', path('b').replace('account-', 'ACCOUNT-'))).toBe(false)
    expect(mayReadRewindPath(null, path('a'))).toBe(false)
    expect(mayReadRewindPath('a', join(rewindRoot(), '2027-01-01', '1.jpg'))).toBe(true)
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

    await pruneInactiveRewind(NOW, 1)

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
    await pruneInactiveRewind(NOW, 14)
    expect(existsSync(old)).toBe(false)
    expect(existsSync(h.imagePaths[0])).toBe(true)
    expect(existsSync(damaged)).toBe(false)
    expect(h.pruneHeldRewindRows).toHaveBeenCalledWith(heldDb('a'), NOW - 14 * DAY)
  })

  it('does not follow a link', async () => {
    const outside = await put(join(h.userData, 'outside', `${NOW - 99 * DAY}.jpg`))
    await frame('a')
    const type = process.platform === 'win32' ? 'junction' : 'dir'
    await symlink(dirname(outside), join(rewindAccountDir('a'), '2026-01-02'), type)
    await symlink(dirname(outside), join(rewindRoot(), '2026-01-03'), type)
    await pruneInactiveRewind(NOW, 14)
    expect(existsSync(outside)).toBe(true)
  })

  it('prunes old day dirs without a known owner by age', async () => {
    const old = await oldLayoutFrame(NOW - 15 * DAY)
    const other = await put(join(rewindRoot(), '2027-01-01', 'notes.txt'))
    await pruneInactiveRewind(NOW, 14)
    expect(existsSync(old)).toBe(false)
    expect(existsSync(other)).toBe(true)
  })
})
