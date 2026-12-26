// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { auth, listeners } = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  listeners: new Set<(user: unknown) => void>()
}))
vi.mock('./firebase', () => ({
  auth,
  onAuthStateChanged: (_: unknown, fn: (user: unknown) => void) => {
    listeners.add(fn)
    return () => listeners.delete(fn)
  }
}))

import {
  addAttachments,
  awaitUploadsSettled,
  clearAttachments,
  getPendingAttachments,
  removeAttachment
} from './chatAttachments'
import type { uploadChatFile } from './chatAttachmentUpload'
import { reconcileAccountForSignIn } from './authTeardown'
import { endSessions } from './ownerGuard'

const file = { name: 'a.txt', mimeType: 'text/plain', size: 1, bytes: new Uint8Array([1]) }
type Deps = Parameters<typeof uploadChatFile>[1]
let deps: Deps[] = []
// Like fetch: it ends when it is stopped.
const upload = ((_: unknown, d: Deps) => {
  deps.push(d)
  return new Promise((_resolve, reject) =>
    d?.signal?.addEventListener('abort', () => reject(new Error('stopped')))
  )
}) as unknown as typeof uploadChatFile

beforeEach(async () => {
  auth.currentUser = { uid: 'one' }
  await reconcileAccountForSignIn('one')
  listeners.forEach((fn) => fn(auth.currentUser))
  clearAttachments()
  deps = []
})

describe('pending files and the session', () => {
  it('stops an upload when the person signs out, also with no chat open', async () => {
    addAttachments([file], { upload })
    const settled = awaitUploadsSettled()
    endSessions()()
    expect(deps[0].signal?.aborted).toBe(true)
    expect(getPendingAttachments()).toEqual([])
    await settled
  })

  it('drops the files when the session ends by itself', () => {
    addAttachments([file], { upload })
    auth.currentUser = null
    listeners.forEach((fn) => fn(null))
    expect(deps[0].signal?.aborted).toBe(true)
    expect(getPendingAttachments()).toEqual([])
  })

  it('lets no file leave after its session, before that is announced', () => {
    addAttachments([file], { upload })
    expect(deps[0].canSend()).toBe(true)
    auth.currentUser = { uid: 'two' }
    expect(deps[0].canSend()).toBe(false)
  })

  it('takes no files while no session is open', () => {
    auth.currentUser = { uid: 'two' } // this device is not ready for it yet
    expect(addAttachments([file], { upload })).toEqual({ accepted: [], rejected: [] })
    expect(getPendingAttachments()).toEqual([])
    expect(deps).toEqual([])
  })

  it('stops only the upload of a file that is taken out', () => {
    const [first] = addAttachments([file, file], { upload }).accepted
    removeAttachment(first.id)
    expect(deps.map((d) => d.signal?.aborted)).toEqual([true, false])
  })
})
