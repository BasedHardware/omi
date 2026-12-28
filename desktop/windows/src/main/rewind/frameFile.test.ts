import { afterEach, describe, expect, it, vi } from 'vitest'
import { mkdtemp, mkdir, open, rm, symlink, writeFile } from 'fs/promises'
import { tmpdir } from 'os'
import { dirname, join } from 'path'
import {
  MAX_REWIND_FRAME_BYTES,
  isRewindFramePath,
  isRewindFrameSizeAllowed,
  readAccountFrame,
  readRewindFrame,
  removeRewindFrame
} from './frameFile'
import { rewindAccountDir, rewindFramePath, rewindRoot } from './paths'
import { setRewindAccount } from './rewindAccount'

const h = vi.hoisted(() => ({ userData: '' }))
vi.mock('electron', () => ({ app: { getPath: () => h.userData } }))

describe('Rewind frame file boundary', () => {
  const root = join('safe', 'rewind')
  const tempPaths: string[] = []

  afterEach(async () => {
    await Promise.all(tempPaths.splice(0).map((path) => rm(path, { recursive: true, force: true })))
  })

  it('accepts only JPEG files inside the frame root', () => {
    expect(isRewindFramePath(root, join(root, '2026-07-19', '1.jpg'))).toBe(true)
    expect(isRewindFramePath(root, join(root, '..', 'outside.jpg'))).toBe(false)
    expect(isRewindFramePath(root, join(root, '1.png'))).toBe(false)
  })

  it('rejects a canonical path that escaped through a link', async () => {
    const temp = await mkdtemp(join(tmpdir(), 'omi-rewind-link-'))
    tempPaths.push(temp)
    const frameRoot = join(temp, 'rewind')
    const outside = join(temp, 'outside')
    const linked = join(frameRoot, 'linked')
    await Promise.all([mkdir(frameRoot), mkdir(outside)])
    await writeFile(join(outside, '1.jpg'), Buffer.from('jpeg'))
    await symlink(outside, linked, process.platform === 'win32' ? 'junction' : 'dir')
    await expect(readRewindFrame(frameRoot, join(linked, '1.jpg'))).rejects.toThrow(
      'invalid frame path'
    )
  })

  it('caps frame bytes before preview or ingest', async () => {
    expect(isRewindFrameSizeAllowed(MAX_REWIND_FRAME_BYTES)).toBe(true)
    expect(isRewindFrameSizeAllowed(MAX_REWIND_FRAME_BYTES + 1)).toBe(false)
    const temp = await mkdtemp(join(tmpdir(), 'omi-rewind-size-'))
    tempPaths.push(temp)
    const frameRoot = join(temp, 'rewind')
    const frame = join(frameRoot, '1.jpg')
    await mkdir(frameRoot)
    const handle = await open(frame, 'w')
    await handle.truncate(MAX_REWIND_FRAME_BYTES + 1)
    await handle.close()
    await expect(readRewindFrame(frameRoot, frame)).rejects.toThrow(
      'frame exceeds preview size limit'
    )
  })

  it('reads a bounded JPEG from the canonical frame root', async () => {
    const temp = await mkdtemp(join(tmpdir(), 'omi-rewind-frame-'))
    tempPaths.push(temp)
    const frameRoot = join(temp, 'rewind')
    const frame = join(frameRoot, '1.jpg')
    await mkdir(frameRoot)
    await writeFile(frame, Buffer.from('jpeg'))
    expect(await readRewindFrame(frameRoot, frame)).toEqual(Buffer.from('jpeg'))
  })

  it('removes a canonical JPEG without following an escaped link', async () => {
    const temp = await mkdtemp(join(tmpdir(), 'omi-rewind-remove-'))
    tempPaths.push(temp)
    const frameRoot = join(temp, 'rewind')
    const outside = join(temp, 'outside')
    const valid = join(frameRoot, 'valid.jpg')
    const linked = join(frameRoot, 'linked')
    await Promise.all([mkdir(frameRoot), mkdir(outside)])
    await writeFile(valid, Buffer.from('jpeg'))
    await writeFile(join(outside, '1.jpg'), Buffer.from('jpeg'))
    await symlink(outside, linked, process.platform === 'win32' ? 'junction' : 'dir')

    await removeRewindFrame(frameRoot, valid)
    await expect(readRewindFrame(frameRoot, valid)).rejects.toThrow()
    await expect(removeRewindFrame(frameRoot, join(linked, '1.jpg'))).rejects.toThrow(
      'invalid frame path'
    )
    expect(await readRewindFrame(outside, join(outside, '1.jpg'))).toEqual(Buffer.from('jpeg'))
  })

  it("reads this account's frames and the older shared ones, and no other", async () => {
    h.userData = await mkdtemp(join(tmpdir(), 'omi-rewind-account-'))
    tempPaths.push(h.userData)
    const put = async (path: string): Promise<string> => {
      await mkdir(dirname(path), { recursive: true })
      await writeFile(path, 'jpeg')
      return path
    }
    const root = rewindRoot()
    const mine = await put(rewindFramePath('a', 1000))
    const shared = await put(join(root, '2027-01-01', '1.jpg'))
    const other = await put(rewindFramePath('b', 1000))
    const erased = await put(join(root, '.trash-1', 'account-1', '2027-01-01', '1.jpg'))
    // Windows gives a long name a short alias; a link stands in for it here.
    await symlink(rewindAccountDir('b'), join(root, 'ACCOUN~1'), 'junction')
    const alias = other.replace(rewindAccountDir('b'), join(root, 'ACCOUN~1'))

    setRewindAccount('a')
    expect(await readAccountFrame(mine)).toEqual(Buffer.from('jpeg'))
    expect(await readAccountFrame(shared)).toEqual(Buffer.from('jpeg'))
    for (const path of [other, erased, alias, join(root, '1.jpg')]) {
      await expect(readAccountFrame(path)).rejects.toThrow()
    }
    setRewindAccount(null)
    await expect(readAccountFrame(mine)).rejects.toThrow('invalid frame path')
  })
})
