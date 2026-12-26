import { expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ wipes: 0, plan: vi.fn(), apply: vi.fn(), setMeta: vi.fn() }))
vi.mock('../ipc/db', () => ({
  applyFileIndexDiff: h.apply,
  getWipeCount: () => h.wipes,
  getFileIndexStats: () => ({ filesIndexed: 0, byType: {} }),
  loadIndexedFileMtimes: () => new Map(),
  getAppMeta: () => null,
  setAppMeta: h.setMeta
}))
vi.mock('./scanPlan', () => ({ planScan: h.plan }))

import { runFileIndex } from './indexer'

it('writes a finished scan, and drops one that local data was wiped under', async () => {
  h.plan.mockResolvedValue({ toUpsert: [], toDelete: [] })
  await runFileIndex()
  expect(h.apply).toHaveBeenCalledTimes(1)

  h.plan.mockImplementation(async () => {
    h.wipes++
    return { toUpsert: [], toDelete: [] }
  })
  h.setMeta.mockClear()
  await runFileIndex()
  expect(h.apply).toHaveBeenCalledTimes(1)
  expect(h.setMeta).not.toHaveBeenCalled()
})
