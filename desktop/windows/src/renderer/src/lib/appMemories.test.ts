// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import {
  appMemoryIdsToDelete,
  APP_MEMORY_TAG,
  purgeAppMemories,
  purgeAppMemoriesOnce
} from './appMemories'
import { resetMemoriesCache } from './memoriesCache'
import type { Memory } from '../hooks/useMemories'

const session = vi.hoisted(() => ({ currentUser: { uid: 'u' } as { uid: string } | null }))
vi.mock('./firebase', () => ({ auth: session }))

const omiApiGet = vi.fn()
const omiApiDelete = vi.fn()

vi.mock('./apiClient', () => ({
  omiApi: {
    get: (...args: unknown[]) => omiApiGet(...args),
    delete: (...args: unknown[]) => omiApiDelete(...args)
  }
}))

function mem(id: string, tags?: string[]): Memory {
  return { id, uid: 'u', content: 'Uses Whatever', tags, created_at: '', updated_at: '' } as Memory
}

describe('appMemoryIdsToDelete', () => {
  it('selects only memories carrying the app-index provenance tag', () => {
    const out = appMemoryIdsToDelete([
      mem('1', [APP_MEMORY_TAG]),
      mem('2', [APP_MEMORY_TAG, 'app-category:browser']),
      mem('3', ['user-note']),
      mem('4', undefined)
    ])
    expect(out.sort()).toEqual(['1', '2'])
  })

  it('returns empty when nothing is tagged (never touches user memories)', () => {
    expect(appMemoryIdsToDelete([mem('1'), mem('2', ['x'])])).toEqual([])
  })

  it('handles empty input', () => {
    expect(appMemoryIdsToDelete([])).toEqual([])
  })
})

// Regression for the pagination-cap Minor fix: purgeAppMemories used to page
// with its own 5000-offset cap and silently missed app-index memories beyond
// it. It now delegates to the shared fetchAllMemories pager (memoriesBulk.ts),
// which has no such cap.
describe('purgeAppMemories', () => {
  const timestamp = '2026-01-01T00:00:00Z'

  const tagged = (id: string) => ({
    ...mem(id, [APP_MEMORY_TAG]),
    is_locked: false,
    created_at: timestamp,
    updated_at: timestamp
  })
  const flag = 'omi.appMemories.purged'
  beforeEach(() => {
    session.currentUser = { uid: 'u' }
    localStorage.setItem('omi.lastSignedInUid', 'u')
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    omiApiGet.mockReset()
    omiApiDelete.mockReset().mockResolvedValue({})
  })

  afterEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it('skips the purge while signed out or before cache ownership is established', async () => {
    session.currentUser = null
    await purgeAppMemoriesOnce()
    session.currentUser = { uid: 'other' }
    await purgeAppMemoriesOnce()
    expect(omiApiGet).not.toHaveBeenCalled()
    expect(localStorage.getItem(flag)).toBeNull()
  })

  it.each(['foreign row', 'session replacement', 'cache switch'])(
    'rejects the full snapshot on %s before sending any delete',
    async (reason) => {
      omiApiGet
        .mockResolvedValueOnce({
          status: 200,
          data: [
            tagged('first'),
            { ...tagged('last'), uid: reason === 'foreign row' ? 'other' : 'u' }
          ]
        })
        .mockImplementationOnce(async () => {
          if (reason === 'session replacement') session.currentUser = { uid: 'u' }
          if (reason === 'cache switch') localStorage.setItem('omi.lastSignedInUid', 'other')
          return { status: 200, data: [] }
        })
      await purgeAppMemoriesOnce()
      expect(omiApiGet).toHaveBeenCalledTimes(reason === 'foreign row' ? 1 : 2)
      expect(omiApiDelete).not.toHaveBeenCalled()
      expect(localStorage.getItem(flag)).toBeNull()
    }
  )

  it.each([
    ['session replacement', 1],
    ['session replacement', 2],
    ['same-user cache reset', 1],
    ['same-user cache reset', 2]
  ] as const)(
    'stops retries and completion on %s during delete with %i row(s)',
    async (change, count) => {
      omiApiGet
        .mockResolvedValueOnce({ status: 200, data: [tagged('a'), tagged('b')].slice(0, count) })
        .mockResolvedValueOnce({ status: 200, data: [] })
      omiApiDelete.mockImplementationOnce(async () => {
        if (change === 'same-user cache reset') resetMemoriesCache()
        else session.currentUser = { uid: 'other' }
      })
      await purgeAppMemoriesOnce()
      expect(omiApiDelete).toHaveBeenCalledTimes(1)
      expect(omiApiDelete.mock.calls[0][1].__canSend()).toBe(false)
      expect(localStorage.getItem(flag)).toBeNull()
    }
  )

  it('marks the purge complete only after a clean pass', async () => {
    omiApiGet
      .mockResolvedValueOnce({ status: 200, data: [tagged('a')] })
      .mockResolvedValueOnce({ status: 200, data: [] })
      .mockResolvedValueOnce({ status: 200, data: [tagged('a')] })
      .mockResolvedValueOnce({ status: 200, data: [] })
    omiApiDelete.mockRejectedValueOnce(new Error('offline'))
    await purgeAppMemoriesOnce()
    expect(localStorage.getItem(flag)).toBeNull()
    await purgeAppMemoriesOnce()
    expect(localStorage.getItem(flag)).toBe('1')
    expect(omiApiDelete).toHaveBeenCalledTimes(2)
  })

  it.each(['locked', 'truncated'])(
    'rejects a %s first page without advancing the offset',
    async (reason) => {
      omiApiGet
        .mockResolvedValueOnce({
          status: 200,
          data: [{ ...tagged('tagged'), is_locked: reason === 'locked' }],
          headers: reason === 'truncated' ? { 'X-Omi-List-Truncated': 'true' } : {}
        })
        .mockResolvedValueOnce({ status: 200, data: [] })
      await purgeAppMemoriesOnce()
      expect(omiApiGet).toHaveBeenCalledTimes(1)
      expect(omiApiDelete).not.toHaveBeenCalled()
      expect(localStorage.getItem(flag)).toBeNull()
    }
  )

  it('does not delete a tagged prefix when a later page is truncated', async () => {
    omiApiGet
      .mockResolvedValueOnce({
        status: 200,
        data: [tagged('tagged')],
        headers: { 'X-Omi-Memory-Next-Cursor': 'next' }
      })
      .mockResolvedValueOnce({
        status: 200,
        data: [],
        headers: { 'X-Omi-List-Truncated': 'true' }
      })

    await expect(purgeAppMemories()).rejects.toThrow()
    expect(omiApiGet).toHaveBeenLastCalledWith('/v3/memories', {
      __canSend: expect.any(Function),
      params: { limit: 500, cursor: 'next' }
    })
    expect(omiApiDelete).not.toHaveBeenCalled()
  })

  it('finds and deletes an app-index memory beyond the old 5000-offset cap', async () => {
    const FULL_PAGES = 26 // 26 * 200 = 5200 — one page past the old cap
    let call = 0
    omiApiGet.mockImplementation(async () => {
      const start = call * 200
      call++
      if (call > FULL_PAGES) return { status: 200, data: [] }
      // One tagged app-index memory lands on the very last page (offset 5000-5199).
      const isLastPage = call === FULL_PAGES
      const page = Array.from({ length: 200 }, (_, i) => ({
        id: `m${start + i}`,
        uid: 'u',
        content: 'x',
        tags: isLastPage && i === 0 ? [APP_MEMORY_TAG] : undefined,
        is_locked: false,
        created_at: timestamp,
        updated_at: timestamp
      }))
      return { status: 200, data: page }
    })

    const deleted = await purgeAppMemories()

    expect(deleted).toBe(1)
    expect(omiApiDelete).toHaveBeenCalledWith('/v3/memories/m5000', {
      __canSend: expect.any(Function)
    })
  })
})
