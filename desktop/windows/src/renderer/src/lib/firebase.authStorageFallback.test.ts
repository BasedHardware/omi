import { afterEach, expect, it, vi } from 'vitest'

const report = vi.fn()
vi.mock('./authStorageFallback', () => ({ reportAuthStorageFallback: report }))
const initializeAuth = vi.fn()
vi.mock('firebase/auth', () => ({
  initializeAuth,
  getAuth: vi.fn(() => ({ currentUser: null })),
  onAuthStateChanged: vi.fn(),
  browserLocalPersistence: {}
}))

afterEach(() => {
  vi.resetModules()
  vi.clearAllMocks()
})

it('reports when auth falls back to its default storage', async () => {
  initializeAuth.mockImplementation(() => {
    throw new Error('init failed')
  })
  expect((await import('./firebase')).auth).toBeDefined()
  expect(report).toHaveBeenCalledTimes(1)
})

it('reports nothing when auth starts normally', async () => {
  initializeAuth.mockReturnValue({ currentUser: null })
  await import('./firebase')
  expect(report).not.toHaveBeenCalled()
})
