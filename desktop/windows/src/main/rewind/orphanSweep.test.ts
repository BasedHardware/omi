import { existsSync } from 'fs'
import { mkdir, mkdtemp, rm, symlink, utimes, writeFile } from 'fs/promises'
import { tmpdir } from 'os'
import { dirname, join } from 'path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  userData: '',
  held: false,
  rowsRead: vi.fn<() => string[]>()
}))
vi.mock('electron', () => ({ app: { getPath: () => h.userData } }))
vi.mock('../ipc/db', () => ({ rewindImagePathsBetween: () => h.rowsRead() }))
vi.mock('./eraseHistory', () => ({ emptyRewindTrash: vi.fn(), finishErase: vi.fn() }))
vi.mock('./heldFile', () => ({ hasHeldRewind: () => h.held }))

import { sweepOrphanedFramesOnce } from './orphanSweep'
import { rewindAccountDir, rewindFramePath, rewindRoot } from './paths'
import { setRewindAccount } from './rewindAccount'

async function put(path: string): Promise<string> {
  await mkdir(dirname(path), { recursive: true })
  await writeFile(path, 'x')
  await utimes(path, 1, 1)
  return path
}

beforeEach(async () => {
  h.userData = await mkdtemp(join(tmpdir(), 'omi-orphan-sweep-'))
  h.held = false
  h.rowsRead.mockReset().mockReturnValue([])
})
afterEach(async () => {
  setRewindAccount(null)
  await rm(h.userData, { recursive: true, force: true })
})

describe('orphan sweep', () => {
  it("removes only the signed-in account's files that have no row", async () => {
    const orphan = await put(rewindFramePath('a', 1000))
    const kept = await put(rewindFramePath('a', 2000))
    const other = await put(rewindFramePath('b', 1000))
    const oldLayout = await put(join(rewindRoot(), '2026-07-14', '1000.jpg'))
    h.rowsRead.mockReturnValue([kept])
    setRewindAccount('a')

    expect(await sweepOrphanedFramesOnce()).toBe(1)
    expect([orphan, kept, other, oldLayout].map(existsSync)).toEqual([false, true, true, true])
  })

  it('does not follow a link out of the folder', async () => {
    const outside = await put(join(h.userData, 'photos', '1000.jpg'))
    await mkdir(rewindAccountDir('a'), { recursive: true })
    const type = process.platform === 'win32' ? 'junction' : 'dir'
    await symlink(dirname(outside), join(rewindAccountDir('a'), '2027-01-02'), type)
    setRewindAccount('a')
    expect(await sweepOrphanedFramesOnce()).toBe(0)
    expect(existsSync(outside)).toBe(true)
  })

  it('removes nothing while signed out or while rows are waiting to be restored', async () => {
    const file = await put(rewindFramePath('a', 1000))
    expect(await sweepOrphanedFramesOnce()).toBe(0)
    setRewindAccount('a')
    h.held = true
    expect(await sweepOrphanedFramesOnce()).toBe(0)
    expect(existsSync(file)).toBe(true)
  })

  it('removes nothing when the account changes during the sweep', async () => {
    const file = await put(rewindFramePath('a', 1000))
    setRewindAccount('a')
    const sweep = sweepOrphanedFramesOnce()
    setRewindAccount('b')
    expect(await sweep).toBe(0)
    expect(existsSync(file)).toBe(true)
  })
})
