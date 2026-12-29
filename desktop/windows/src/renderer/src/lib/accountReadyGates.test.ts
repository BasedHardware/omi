// The Rewind session relay and the provider-key enrollment wait until local data is set up
// for the account that signed in.
import { beforeEach, expect, it, vi } from 'vitest'

type FakeUser = { uid: string; getIdToken: () => Promise<string> }
const h = vi.hoisted(() => ({
  ready: () => {},
  auth: { currentUser: null as FakeUser | null },
  onState: [] as ((user: FakeUser) => void)[],
  onToken: [] as ((user: FakeUser) => void)[]
}))
vi.mock('firebase/app', () => ({ initializeApp: () => ({}) }))
vi.mock('firebase/auth', () => ({
  initializeAuth: () => h.auth,
  onAuthStateChanged: (_auth: unknown, cb: (user: FakeUser) => void) => h.onState.push(cb),
  onIdTokenChanged: (_auth: unknown, cb: (user: FakeUser) => void) => h.onToken.push(cb),
  browserLocalPersistence: {}
}))
vi.mock('./encryptedAuthPersistence', () => ({
  encryptedAuthPersistence: {},
  scrubLegacyPlaintextAuth: async () => {}
}))
vi.mock('../../../shared/byok', () => ({ isByokActive: () => true }))
vi.mock('./authTeardown', () => ({
  accountReady: () => true,
  whenAccountReady: () => new Promise<void>((r) => (h.ready = r)),
  teardownUserData: vi.fn()
}))

const omi = {
  rewindSetEmbedSession: vi.fn(async () => {}),
  byokGetAll: vi.fn(async () => ({})),
  byokEnroll: vi.fn(async () => {})
}
const user: FakeUser = { uid: 'a', getIdToken: async () => 'token-a' }
const flush = (): Promise<void> => new Promise((r) => setTimeout(r, 0))

beforeEach(async () => {
  vi.clearAllMocks()
  vi.stubGlobal('window', { omi })
  h.auth.currentUser = user
  const { startRewindEmbedHost } = await import('./rewindEmbedHost')
  startRewindEmbedHost()
})

it('relays the Rewind session only when the account is ready', async () => {
  h.onToken[0](user)
  await flush()
  expect(omi.rewindSetEmbedSession).not.toHaveBeenCalled()
  h.ready()
  await flush()
  expect(omi.rewindSetEmbedSession).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ token: 'token-a' })
  )
})

it('reads and enrolls provider keys only when the account is ready', async () => {
  h.onState[0](user)
  await flush()
  expect(omi.byokGetAll).not.toHaveBeenCalled()
  h.ready()
  await flush()
  expect(omi.byokEnroll).toHaveBeenCalledExactlyOnceWith('token-a')
})
