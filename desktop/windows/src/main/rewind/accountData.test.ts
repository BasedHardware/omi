import { existsSync, writeFileSync } from 'fs'
import { mkdir, mkdtemp, readdir, rm, symlink, writeFile } from 'fs/promises'
import { tmpdir } from 'os'
import { dirname, join } from 'path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  userData: '',
  imagePaths: [] as string[],
  wipeUserData: vi.fn(async () => {}),
  holdRewindRows: vi.fn<(file: string) => void>(),
  restoreRewindRows: vi.fn<(file: string) => void>(),
  pruneHeldRewindRows: vi.fn(),
  retentionDays: 14
}))
vi.mock('electron', () => ({ app: { getPath: () => h.userData } }))
vi.mock('../ipc/db', () => ({
  allRewindImagePaths: () => h.imagePaths,
  wipeUserData: h.wipeUserData,
  holdRewindRows: h.holdRewindRows,
  restoreRewindRows: h.restoreRewindRows,
  pruneHeldRewindRows: h.pruneHeldRewindRows
}))
vi.mock('./rewindSettings', () => ({
  getPersistedRewindSettings: () => ({ retentionDays: h.retentionDays })
}))

import {
  clearAccountData,
  emptyRewindTrash,
  hasHeldRewind,
  pruneInactiveRewind,
  restoreAccountData
} from './accountData'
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

beforeEach(async () => {
  h.userData = await mkdtemp(join(tmpdir(), 'omi-account-data-'))
  h.imagePaths = []
  h.retentionDays = 14
  vi.clearAllMocks()
  h.wipeUserData.mockResolvedValue(undefined)
  h.holdRewindRows.mockImplementation((file) => void writeSync(file))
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

  it('keeps the files when the rows could not be wiped', async () => {
    const mine = await frame('a')
    h.imagePaths = [mine]
    h.wipeUserData.mockRejectedValueOnce(new Error('locked'))
    await expect(clearAccountData('a', 'sign-out')).rejects.toThrow('locked')
    expect(existsSync(mine)).toBe(true)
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
    expect(h.holdRewindRows).toHaveBeenCalledWith(heldDb('a'))
    expect(h.holdRewindRows.mock.invocationCallOrder[0]).toBeLessThan(
      h.wipeUserData.mock.invocationCallOrder[0]
    )
    expect(existsSync(mine)).toBe(true)

    restoreAccountData('b')
    expect(h.restoreRewindRows).not.toHaveBeenCalled()
    restoreAccountData('a')
    expect(h.restoreRewindRows).toHaveBeenCalledWith(heldDb('a'))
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

  it('sets an unreadable file aside instead of failing for good', async () => {
    h.imagePaths = [await frame('a')]
    writeSync(heldDb('a'))
    h.holdRewindRows.mockImplementationOnce(() => {
      throw new Error('not a database')
    })
    await clearAccountData('a', 'switch')
    expect(h.holdRewindRows).toHaveBeenCalledTimes(2)
    expect(await readdir(rewindAccountDir('a'))).toContain('held-unreadable.db')
  })

  it('keeps the held rows when they cannot be restored', async () => {
    h.imagePaths = [await frame('a')]
    await clearAccountData('a', 'switch')
    h.restoreRewindRows.mockImplementationOnce(() => {
      throw new Error('locked')
    })
    expect(() => restoreAccountData('a')).toThrow('locked')
    expect(hasHeldRewind('a')).toBe(true)
  })
})

describe('retention for accounts that are not signed in', () => {
  it("uses the owner's setting, not the next account's", async () => {
    h.retentionDays = 30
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

  it('prunes old day dirs without a known owner by age', async () => {
    const old = await oldLayoutFrame(NOW - 15 * DAY)
    const other = await put(join(rewindRoot(), '2027-01-01', 'notes.txt'))
    await pruneInactiveRewind(NOW, 14)
    expect(existsSync(old)).toBe(false)
    expect(existsSync(other)).toBe(true)
  })
})
