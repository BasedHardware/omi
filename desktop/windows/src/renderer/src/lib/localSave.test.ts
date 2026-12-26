import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { auth } = vi.hoisted(() => ({ auth: { currentUser: null as { uid: string } | null } }))
vi.mock('./firebase', () => ({ auth }))

import {
  getLocalDataId,
  handLocalDataTo,
  startNewLocalData,
  takesRecording
} from '../../../main/rewind/rewindAccount'
import type { LocalConversation } from '../../../shared/types'
import { captureLocalSave } from './localSave'

const conversation = { id: 'one' } as LocalConversation
// The real rule of the main process.
const insertLocalConversation = vi.fn(async (_: unknown, id: number, owner: string) =>
  takesRecording(id, owner)
)
const localDataId = vi.fn(async () => getLocalDataId())

beforeEach(() => {
  vi.clearAllMocks()
  auth.currentUser = { uid: 'a' }
  startNewLocalData()
  handLocalDataTo('a')
  vi.stubGlobal('window', { omi: { insertLocalConversation, localDataId } })
})
afterEach(() => vi.unstubAllGlobals())

describe('captureLocalSave', () => {
  it('saves into the local data it started in, also after the session expired', async () => {
    const { save, signedIn } = captureLocalSave()
    expect(signedIn()).toBe(true)
    auth.currentUser = null
    expect(await save(conversation)).toBe(true)
    expect(insertLocalConversation).toHaveBeenCalledExactlyOnceWith(
      conversation,
      getLocalDataId(),
      'a'
    )
    expect(signedIn()).toBe(false)
  })

  it('saves nothing once that was cleared', async () => {
    const { save } = captureLocalSave()
    startNewLocalData()
    expect(await save(conversation)).toBe(false)
  })

  it('refuses aloud while the local data belongs to nobody yet', async () => {
    startNewLocalData()
    await expect(captureLocalSave().save(conversation)).rejects.toThrow('not ready')
  })

  it('refuses aloud when it started without an account or without an answer', async () => {
    localDataId.mockRejectedValueOnce(new Error('gone'))
    await expect(captureLocalSave().save(conversation)).rejects.toThrow('not known')
    auth.currentUser = null
    const { save, signedIn } = captureLocalSave()
    expect(signedIn()).toBe(false)
    auth.currentUser = { uid: 'a' }
    await expect(save(conversation)).rejects.toThrow('not known')
    expect(signedIn()).toBe(false)
    expect(insertLocalConversation).not.toHaveBeenCalled()
  })
})
