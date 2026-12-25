import { beforeEach, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ sameOwner: true, get: vi.fn(), post: vi.fn(), save: vi.fn() }))
vi.mock('./ownerGuard', () => ({ captureOwner: () => () => h.sameOwner }))
vi.mock('./apiClient', () => ({ omiApi: { get: h.get, post: h.post } }))

import { buildLocalGraph } from './kgSynthesis'

beforeEach(() => {
  vi.clearAllMocks()
  h.sameOwner = true
  h.get.mockResolvedValue({ data: [] })
  h.post.mockResolvedValue({ data: { nodes: [], edges: [] } })
  vi.stubGlobal('window', {
    omi: {
      kgFileIndexDigest: async () => ({
        totalFiles: 3,
        byExtension: [],
        activeFolders: [],
        apps: []
      }),
      indexFilesApps: async () => [],
      getAppUsage: async () => [],
      kgSaveGraph: h.save
    }
  })
})

it('saves the graph for the account that started the build', async () => {
  expect((await buildLocalGraph()).lastBuiltAt).not.toBeNull()
  expect(h.save).toHaveBeenCalledTimes(1)
})

it('saves nothing when the account changed during extraction', async () => {
  h.post.mockImplementation(async () => {
    h.sameOwner = false
    return { data: { nodes: [], edges: [] } }
  })
  expect(await buildLocalGraph()).toEqual({ nodeCount: 0, edgeCount: 0, lastBuiltAt: null })
  expect(h.save).not.toHaveBeenCalled()
})

it('sends no evidence when the account changed while it was read', async () => {
  h.get.mockImplementation(async () => {
    h.sameOwner = false
    return { data: [] }
  })
  await buildLocalGraph()
  expect(h.post).not.toHaveBeenCalled()
})
