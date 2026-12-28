// Sign-out and the account's own provider keys, through the real IPC handlers, the real
// key store and a stand-in for the backend, which keeps one enrollment per account.
import { mkdtempSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { afterAll, beforeEach, expect, it, vi } from 'vitest'

type Handler = (event: unknown, ...args: unknown[]) => unknown
type FakeUser = { uid: string; getIdToken: () => Promise<string> }
const h = vi.hoisted(() => ({
  dir: '',
  readable: true,
  handlers: new Map<string, Handler>(),
  auth: { currentUser: null as FakeUser | null }
}))
vi.mock('electron', () => ({
  app: { getPath: () => h.dir },
  safeStorage: {
    isEncryptionAvailable: () => true,
    encryptString: (text: string) => Buffer.from(text, 'utf8'),
    decryptString: (data: Buffer) => {
      if (!h.readable) throw new Error('cannot decrypt')
      return data.toString('utf8')
    }
  },
  ipcMain: { handle: (channel: string, fn: Handler) => h.handlers.set(channel, fn) },
  webContents: { getAllWebContents: () => [] }
}))
vi.mock('../../../main/codingAgent/piMonoSession', () => ({ notifyPiMonoByokChanged: () => {} }))
vi.mock('firebase/app', () => ({ initializeApp: () => ({}) }))
vi.mock('firebase/auth', () => ({
  initializeAuth: () => h.auth,
  onAuthStateChanged: () => () => {},
  signOut: async () => {
    h.auth.currentUser = null
  },
  browserLocalPersistence: {}
}))
vi.mock('./encryptedAuthPersistence', () => ({
  encryptedAuthPersistence: {},
  scrubLegacyPlaintextAuth: async () => {}
}))

import { registerByokHandlers } from '../../../main/ipc/byok'
import { reconcileAccountForSignIn } from './authTeardown'
import { signOutUser } from './firebase'

h.dir = mkdtempSync(join(tmpdir(), 'sign-out-byok-'))
registerByokHandlers()
afterAll(() => rmSync(h.dir, { recursive: true, force: true }))

const call = (channel: string, ...args: unknown[]): Promise<unknown> =>
  Promise.resolve().then(() => h.handlers.get(channel)!({}, ...args))

/** Accounts with a live enrollment, and every call that changed one. */
const enrolled = new Set<string>()
let changes: string[] = []
const omi = {
  byokClearAll: () => call('byok:clearAll'),
  byokClearCodex: () => call('byok:clearCodex'),
  byokValidatedProviders: vi.fn(() => call('byok:validatedProviders')),
  byokDeactivate: (token: string) => call('byok:deactivate', token),
  rewindSetAccount: async () => {}
}

async function signIn(uid: string): Promise<void> {
  h.auth.currentUser = { uid, getIdToken: async () => uid }
  await reconcileAccountForSignIn(uid)
}

async function enableKeysHere(uid: string): Promise<void> {
  await call('byok:set', 'openai', `sk-${uid}`)
  await call('byok:enroll', uid)
}

beforeEach(async () => {
  h.readable = true
  enrolled.clear()
  changes = []
  const stored = new Map<string, string>()
  const localStorage = {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => void stored.set(key, value),
    removeItem: (key: string) => void stored.delete(key),
    key: (index: number) => [...stored.keys()][index] ?? null,
    get length() {
      return stored.size
    }
  }
  vi.stubGlobal('localStorage', localStorage)
  vi.stubGlobal('window', { omi, localStorage, dispatchEvent: () => true })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (url.endsWith('/v1/users/me/byok-active')) {
      const uid = (init.headers as Record<string, string>).Authorization.replace('Bearer ', '')
      changes.push(`${init.method} ${uid}`)
      if (init.method === 'POST') enrolled.add(uid)
      else enrolled.delete(uid)
    }
    return new Response('{}')
  })
  await call('byok:clearAll')
})

it('a PC without keys leaves the account as it is', async () => {
  enrolled.add('a') // another device
  await signIn('a')
  await signOutUser()
  expect(changes).toEqual([])
  expect(enrolled.has('a')).toBe(true)
  expect(h.auth.currentUser).toBeNull()
})

it('a PC that switched the keys on switches them off and erases them here', async () => {
  await signIn('a')
  await enableKeysHere('a')
  await signOutUser()
  expect(changes).toEqual(['POST a', 'DELETE a'])
  expect(await call('byok:getAll')).toEqual({})
  expect(await call('byok:validatedProviders')).toEqual([])
})

// Known gap: the backend keeps one enrollment per account and does not say who made it.
it('cannot tell that another device enrolled the account too', async () => {
  enrolled.add('a') // another device
  await signIn('a')
  await enableKeysHere('a')
  await signOutUser()
  expect(changes).toEqual(['POST a', 'DELETE a'])
})

it('sends nothing when the stored keys cannot be decrypted, and still erases them', async () => {
  await signIn('a')
  await enableKeysHere('a')
  h.readable = false
  await signOutUser()
  expect(changes).toEqual(['POST a'])
  h.readable = true
  expect(await call('byok:getAll')).toEqual({})
})

it('sends nothing when the key store does not answer, and still erases the keys', async () => {
  await signIn('a')
  await enableKeysHere('a')
  omi.byokValidatedProviders.mockRejectedValueOnce(new Error('ipc down'))
  await signOutUser()
  expect(changes).toEqual(['POST a'])
  expect(await call('byok:getAll')).toEqual({})
})

it('sends nothing for a key that was stored but never accepted', async () => {
  enrolled.add('a') // another device
  await signIn('a')
  await call('byok:set', 'openai', 'sk-new')
  await signOutUser()
  expect(changes).toEqual([])
})

it('the next account on this PC gets no keys and keeps its own enrollment', async () => {
  enrolled.add('b') // another device
  await signIn('a')
  await enableKeysHere('a')
  h.auth.currentUser = null // the session of "a" ended without a sign-out
  await signIn('b')
  expect(await call('byok:getAll')).toEqual({})
  await signOutUser()
  expect(changes).toEqual(['POST a'])
  expect(enrolled.has('b')).toBe(true)
})

it('an account that signs in while the key store answers keeps its own enrollment', async () => {
  enrolled.add('b') // another device
  await signIn('a')
  await enableKeysHere('a')
  omi.byokValidatedProviders.mockImplementationOnce(async () => {
    const providers = await call('byok:validatedProviders')
    h.auth.currentUser = { uid: 'b', getIdToken: async () => 'b' }
    return providers
  })
  await signOutUser()
  expect(changes).toEqual(['POST a', 'DELETE a'])
  expect(enrolled.has('b')).toBe(true)
})

it('clearing the keys in Settings still switches them off', async () => {
  await signIn('a')
  await enableKeysHere('a')
  await call('byok:clearAll')
  await call('byok:enroll', 'a')
  expect(changes).toEqual(['POST a', 'DELETE a'])
})
