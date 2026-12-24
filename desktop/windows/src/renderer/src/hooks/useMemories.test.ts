// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, act, cleanup, waitFor } from '@testing-library/react'

// C9: the backend binds PATCH /v3/memories/{id} and /v3/memories/{id}/visibility
// `value` as a QUERY param (a plain `value: str` function arg — see edit_memory /
// update_memory_visibility in backend/routers/memories.py), not a JSON body. Mac
// sends `{value}` as a body and may 422 in production; these tests pin the
// query-param form so a future edit can't silently regress to Mac's shape.
const session = vi.hoisted(() => ({ currentUser: { uid: 'u' } }))
vi.mock('../lib/firebase', () => ({ auth: session }))
const omiApiGet = vi.fn()
const omiApiPost = vi.fn()
const omiApiPatch = vi.fn()
const omiApiDelete = vi.fn()

vi.mock('../lib/apiClient', () => ({
  omiApi: {
    get: (...args: unknown[]) => omiApiGet(...args),
    post: (...args: unknown[]) => omiApiPost(...args),
    patch: (...args: unknown[]) => omiApiPatch(...args),
    delete: (...args: unknown[]) => omiApiDelete(...args)
  }
}))

import { cache, resetMemoriesCache } from '../lib/memoriesCache'
import { useMemories, type Memory } from './useMemories'

const memory = (id: string, content: string, visibility?: string): unknown => ({
  id,
  uid: 'u',
  content,
  visibility,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z'
})

beforeEach(() => {
  omiApiGet.mockReset().mockImplementation(async (_, { params }) => ({
    status: 200,
    data: params.offset === 0 ? [memory('m1', 'Original content', 'private')] : []
  }))
  omiApiPost.mockReset()
  omiApiPatch.mockReset().mockResolvedValue({ data: { status: 'ok' } })
  omiApiDelete.mockReset().mockResolvedValue({ data: { status: 'ok' } })
})

// Fakes GET /v3/memories pagination: hard page cap 500, no first-page expansion.
function fakeBackend(total: number, deviceScopeHeader?: string, lifecycleHeader?: string) {
  return async (
    _path: string,
    config: { params: { limit: number; offset: number } }
  ): Promise<{ status: number; data: Partial<Memory>[]; headers?: Record<string, string> }> => {
    const { limit, offset } = config.params
    const effectiveLimit = Math.min(limit, 500)
    const end = Math.min(offset + effectiveLimit, total)
    const data = (
      offset >= total
        ? []
        : Array.from({ length: end - offset }, (_, i) => memory(`m${offset + i}`, `c${offset + i}`))
    ) as Partial<Memory>[]
    return {
      status: 200,
      data,
      headers: {
        ...(deviceScopeHeader
          ? { 'x-omi-memory-device-scope-supported': deviceScopeHeader }
          : {}),
        ...(lifecycleHeader
          ? { 'x-omi-memory-canonical-lifecycle-exposed': lifecycleHeader }
          : {})
      }
    }
  }
}

afterEach(cleanup)

// useMemories keeps a module-level singleton cache (shared across every mount,
// by design — see cache/subscribers in useMemories.ts) so it survives between
// tests in this file. Force a fresh fetch via refresh() at the start of each
// test instead of relying on the mount-time effect, which only fires once
// per module lifetime (`if (cache.loaded) return`) — that keeps tests
// order-independent regardless of what a prior test left in the cache.
describe('useMemories — edit/visibility query-param contract (C9)', () => {
  it('createMemory sends the requested manual category', async () => {
    omiApiPost.mockResolvedValue({ data: memory('m2', 'Added memory', 'private') })
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.createMemory('Added memory', { category: 'manual' })
    })
    expect(omiApiPost).toHaveBeenCalledWith('/v3/memories', {
      content: 'Added memory',
      category: 'manual'
    })
  })

  it('editMemory sends the new content as a query param, not a JSON body', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })

    await act(async () => {
      await result.current.editMemory('m1', 'Updated content')
    })

    expect(omiApiPatch).toHaveBeenCalledTimes(1)
    const [path, body, config] = omiApiPatch.mock.calls[0]
    expect(path).toBe('/v3/memories/m1')
    expect(body).toBeNull() // never a {value} JSON body — that's Mac's 422-prone shape
    expect(config).toEqual({ params: { value: 'Updated content' } })
  })

  it('setMemoryVisibility sends the new value as a query param on the /visibility route', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })

    await act(async () => {
      await result.current.setMemoryVisibility('m1', 'public')
    })

    expect(omiApiPatch).toHaveBeenCalledTimes(1)
    const [path, body, config] = omiApiPatch.mock.calls[0]
    expect(path).toBe('/v3/memories/m1/visibility')
    expect(body).toBeNull()
    expect(config).toEqual({ params: { value: 'public' } })
  })

  it('reverts the local cache and rethrows when the edit request fails', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    omiApiPatch.mockRejectedValueOnce(new Error('network down'))

    await expect(
      act(async () => {
        await result.current.editMemory('m1', 'This will not stick')
      })
    ).rejects.toThrow('network down')

    expect(result.current.memories.find((m) => m.id === 'm1')?.content).toBe('Original content')
  })
})

describe('useMemories — pagination and delete', () => {
  it('keeps legacy/v1/future text rows readable while evidence stays optional and inert', async () => {
    const firstPage = {
      status: 200,
      data: [
        memory('legacy', 'Legacy text'),
        {
          ...(memory('current', 'Current text') as Record<string, unknown>),
          ledger_schema_version: 'knowledge_ledger.v1',
          kind: 'fact',
          status: 'active',
          subject_scope: 'primary_user',
          slot: 'home_city',
          body: 'wrong-kind-body',
          currency: 0.82,
          currency_band: 'current',
          as_of: '2026-08-22T00:00:00Z',
          belief_class: 'preference',
          half_life_days: 180,
          belief_computed_at: '2026-08-23T00:00:00Z',
          trigger_condition: { wrong: true },
          intent_backed: 'true',
          curation_weight: '3',
          write_reason: 'bad-reason',
          valid_at: 42,
          subject_entity_id: 42,
          evidence: [
            null,
            'malformed',
            { evidence_id: 'missing-group' },
            { evidence_id: 'current-evidence', independence_group: 'current-group' }
          ]
        },
        {
          ...(memory('future', 'Future text') as Record<string, unknown>),
          ledger_schema_version: 'knowledge_ledger.v2',
          kind: 'fact',
          status: 'active',
          subject_scope: 'primary_user',
          body: 'Future body must stay inert',
          slot: 'future-slot',
          trigger_condition: { unsupported: true },
          intent_backed: true,
          curation_weight: 3,
          write_reason: 'direct_user_statement',
          valid_at: '2026-08-23T00:00:00Z',
          subject_entity_id: 'user-1',
          evidence: [null, 'malformed']
        }
      ]
    }
    omiApiGet.mockImplementation(async (_, { params }) =>
      params.offset ? { status: 200, data: [] } : firstPage
    )
    const { result } = renderHook(() => useMemories())

    await act(async () => {
      await result.current.refresh()
    })

    expect(result.current.memories.map((item) => item.content)).toEqual([
      'Legacy text',
      'Current text',
      'Future text'
    ])
    expect(result.current.memories[0]).not.toHaveProperty('kind')
    expect(result.current.memories[1]).toMatchObject({ kind: 'fact', status: 'active' })
    expect(result.current.memories[1]).toMatchObject({ slot: 'home_city' })
    for (const field of ['currency', 'currency_band', 'as_of', 'belief_class', 'half_life_days', 'belief_computed_at']) {
      expect(result.current.memories[1]).not.toHaveProperty(field)
    }
    expect(result.current.memories[1].evidence).toEqual([
      { evidence_id: 'current-evidence', independence_group: 'current-group' }
    ])
    for (const field of [
      'body',
      'trigger_condition',
      'intent_backed',
      'curation_weight',
      'write_reason',
      'valid_at',
      'subject_entity_id'
    ]) {
      expect(result.current.memories[1]).not.toHaveProperty(field)
    }
    expect(result.current.memories[2]).not.toHaveProperty('kind')
    expect(result.current.memories[2]).not.toHaveProperty('status')
    expect(result.current.memories[2]).not.toHaveProperty('body')
    expect(result.current.memories[2]).not.toHaveProperty('slot')
    expect(result.current.memories[2]).not.toHaveProperty('trigger_condition')
    expect(result.current.memories[2]).not.toHaveProperty('intent_backed')
    expect(result.current.memories[2]).not.toHaveProperty('curation_weight')
    expect(result.current.memories[2]).not.toHaveProperty('write_reason')
    expect(result.current.memories[2]).not.toHaveProperty('valid_at')
    expect(result.current.memories[2]).not.toHaveProperty('subject_entity_id')
    expect(result.current.memories[2].evidence).toEqual([])
  })

  it('pages past the first server page instead of stopping at it', async () => {
    // Backend hard-caps pages at 500. Display path must page the whole set.
    omiApiGet.mockImplementation(fakeBackend(1200))
    const { result } = renderHook(() => useMemories())

    await act(async () => {
      await result.current.refresh()
    })

    expect(result.current.memories).toHaveLength(1200)
    expect(result.current.memories.some((m) => m.id === 'm1199')).toBe(true)
    expect(omiApiGet).toHaveBeenCalledWith('/v3/memories', {
      __canSend: expect.any(Function),
      params: { limit: 500, offset: 500 }
    })
  })

  it('establishes canonical lifecycle from an empty list with device-scope support', async () => {
    omiApiGet.mockImplementation(fakeBackend(0, 'true'))
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    expect(result.current.canonicalLifecycleExposed).toBe(true)
    expect(result.current.memories).toEqual([])
  })

  it('ignores the retired lifecycle header on a successful list', async () => {
    omiApiGet.mockImplementation(fakeBackend(2, 'true', 'false'))
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    expect(result.current.canonicalLifecycleExposed).toBe(true)

    omiApiGet.mockImplementation(fakeBackend(2, 'false', 'true'))
    await act(async () => {
      await result.current.refresh()
    })
    expect(result.current.canonicalLifecycleExposed).toBe(false)

    // As with the retired signal, an absent capability on a later response
    // leaves the established in-session value alone.
    omiApiGet.mockImplementation(fakeBackend(2, 'true'))
    await act(async () => {
      await result.current.refresh()
    })
    expect(result.current.canonicalLifecycleExposed).toBe(true)

    omiApiGet.mockImplementation(fakeBackend(2))
    await act(async () => {
      await result.current.refresh()
    })
    expect(result.current.canonicalLifecycleExposed).toBe(true)
  })

  it('deleteMemory drops the row optimistically and reverts on failure', async () => {
    omiApiGet.mockImplementation(fakeBackend(3))
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    expect(result.current.memories).toHaveLength(3)

    await act(async () => {
      await result.current.deleteMemory('m1')
    })
    expect(omiApiDelete).toHaveBeenCalledWith('/v3/memories/m1')
    expect(result.current.memories.some((m) => m.id === 'm1')).toBe(false)

    omiApiDelete.mockRejectedValueOnce(new Error('offline'))
    await expect(
      act(async () => {
        await result.current.deleteMemory('m0')
      })
    ).rejects.toThrow('offline')
    // The failed delete is walked back — the row is still present.
    expect(result.current.memories.some((m) => m.id === 'm0')).toBe(true)
  })
})

describe('useMemories snapshot validation', () => {
  afterEach(() => {
    cleanup()
    resetMemoriesCache()
    localStorage.clear()
  })

  it('retries a failed first load on the next mount and clears the stale error', async () => {
    resetMemoriesCache()
    localStorage.setItem('omi.lastSignedInUid', 'u')
    localStorage.setItem('omi.cache.memories.u', JSON.stringify([memory('old', 'previous')]))
    omiApiGet.mockRejectedValueOnce({ response: { data: { detail: 'unavailable' } } })
    const first = renderHook(() => useMemories())
    await waitFor(() => expect(first.result.current.error).toBe('unavailable'))
    expect(first.result.current.memories.map((m) => m.id)).toEqual(['old'])
    expect(cache.loaded).toBe(false)
    first.unmount()

    const second = renderHook(() => useMemories())
    await waitFor(() => expect(second.result.current.error).toBeNull())
    expect(second.result.current.memories.map((m) => m.id)).toEqual(['m1'])
  })

  it.each(['reset', 'same-uid replacement', 'stale error'])(
    'does not resume a stale refresh after %s',
    async (change) => {
      resetMemoriesCache()
      localStorage.setItem('omi.lastSignedInUid', 'u')
      const { result, unmount } = renderHook(() => useMemories())
      await waitFor(() => expect(result.current.loading).toBe(false))
      omiApiGet.mockClear()
      let finish!: () => void
      omiApiGet.mockImplementationOnce(
        () =>
          new Promise((resolve, reject) => {
            finish = () =>
              change === 'stale error'
                ? reject(new Error('old session error'))
                : resolve({
                    status: 200,
                    data: [memory('old', 'old session')],
                    headers: { 'x-omi-memory-next-cursor': 'stale' }
                  })
          })
      )
      const pending = result.current.refresh()
      const canSend = omiApiGet.mock.calls[0][1].__canSend
      expect(canSend()).toBe(true)
      unmount()
      if (change === 'same-uid replacement') session.currentUser = { uid: 'u' }
      else resetMemoriesCache()
      localStorage.removeItem('omi.cache.memories.u')
      const before = cache.list
      expect(canSend()).toBe(false)
      finish()
      await pending
      expect(omiApiGet).toHaveBeenCalledTimes(1)
      expect(cache.list).toBe(before)
      expect(cache.loaded).toBe(change === 'same-uid replacement')
      expect(cache.error).toBeNull()
      expect(localStorage.getItem('omi.cache.memories.u')).toBeNull()
    }
  )

  it.each(['failed', 'truncated', 'malformed', 'foreign owner'])(
    'keeps the complete cache after a %s second page',
    async (reason) => {
      resetMemoriesCache()
      localStorage.setItem('omi.lastSignedInUid', 'u')
      omiApiGet.mockImplementation(fakeBackend(3, 'true'))
      const { result } = renderHook(() => useMemories())
      await act(async () => {
        await result.current.refresh()
      })
      const before = cache.list
      const persisted = localStorage.getItem('omi.cache.memories.u')
      expect(before).toHaveLength(3)
      expect(persisted).toBeTruthy()
      omiApiGet.mockResolvedValueOnce({
        status: 200,
        data: [memory('partial', 'partial')],
        headers: {
          'x-omi-memory-next-cursor': 'next',
          'x-omi-memory-device-scope-supported': 'false'
        }
      })
      if (reason === 'failed') omiApiGet.mockRejectedValueOnce(new Error('offline'))
      else if (reason === 'truncated')
        omiApiGet.mockResolvedValueOnce({
          status: 200,
          data: [],
          headers: { 'x-omi-list-truncated': 'true' }
        })
      else if (reason === 'foreign owner')
        omiApiGet.mockResolvedValueOnce({
          status: 200,
          data: [{ ...(memory('other', 'other owner') as Memory), uid: 'other' }]
        })
      else
        omiApiGet.mockResolvedValueOnce({
          status: 200,
          data: [{ id: 'malformed', uid: 'u', content: '   ' }]
        })
      await act(async () => {
        await result.current.refresh()
      })
      expect(result.current.error).toBeTruthy()
      expect(cache.list).toBe(before)
      expect(cache.canonicalLifecycleExposed).toBe(true)
      expect(result.current.memories).toBe(before)
      expect(localStorage.getItem('omi.cache.memories.u')).toBe(persisted)
      omiApiGet.mockImplementation(fakeBackend(4, 'false'))
      await act(async () => {
        await result.current.refresh()
      })
      expect(result.current.memories).toHaveLength(4)
      expect(result.current.canonicalLifecycleExposed).toBe(false)
    }
  )
})
