// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, act, cleanup } from '@testing-library/react'

// C9: the backend binds PATCH /v3/memories/{id} and /v3/memories/{id}/visibility
// `value` as a QUERY param (a plain `value: str` function arg — see edit_memory /
// update_memory_visibility in backend/routers/memories.py). A JSON body may
// accompany it, but must never replace the required query parameter.
const omiApiGet = vi.fn()
const omiApiPost = vi.fn()
const omiApiPatch = vi.fn()
const omiApiDelete = vi.fn()
let authGeneration = 0

vi.mock('../lib/apiClient', () => ({
  omiApi: {
    get: (...args: unknown[]) => omiApiGet(...args),
    post: (...args: unknown[]) => omiApiPost(...args),
    patch: (...args: unknown[]) => omiApiPatch(...args),
    delete: (...args: unknown[]) => omiApiDelete(...args)
  }
}))

vi.mock('../lib/authSessionScope', () => ({
  getAuthSessionGeneration: () => authGeneration,
  captureAuthRequestScope: (generation: number) => ({ __authGeneration: generation })
}))

import { cache, publish } from '../lib/memoriesCache'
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
  authGeneration = 0
  omiApiGet.mockReset().mockResolvedValue({ data: [memory('m1', 'Original content', 'private')] })
  omiApiPost.mockReset()
  omiApiPatch.mockReset().mockResolvedValue({ data: { status: 'ok' } })
  omiApiDelete.mockReset().mockResolvedValue({ data: { status: 'ok' } })
})

// Fakes GET /v3/memories pagination: hard page cap 500, no first-page expansion.
function fakeBackend(total: number, deviceScopeHeader?: string, lifecycleHeader?: string) {
  return async (
    _path: string,
    config: { params: { limit: number; offset: number } }
  ): Promise<{ data: Partial<Memory>[]; headers?: Record<string, string> }> => {
    const { limit, offset } = config.params
    const effectiveLimit = Math.min(limit, 500)
    const end = Math.min(offset + effectiveLimit, total)
    const data = (
      offset >= total
        ? []
        : Array.from({ length: end - offset }, (_, i) => memory(`m${offset + i}`, `c${offset + i}`))
    ) as Partial<Memory>[]
    return {
      data,
      headers: {
        ...(deviceScopeHeader ? { 'x-omi-memory-device-scope-supported': deviceScopeHeader } : {}),
        ...(lifecycleHeader ? { 'x-omi-memory-canonical-lifecycle-exposed': lifecycleHeader } : {})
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
    expect(omiApiPost).toHaveBeenCalledWith(
      '/v3/memories',
      { content: 'Added memory', category: 'manual' },
      { __authGeneration: 0 }
    )
  })

  it('editMemory preserves the required query param alongside the JSON body', async () => {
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
    expect(body).toEqual({ value: 'Updated content' })
    expect(config).toEqual({ params: { value: 'Updated content' }, __authGeneration: 0 })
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
    expect(body).toEqual({ value: 'public' })
    expect(config).toEqual({ params: { value: 'public' }, __authGeneration: 0 })
  })

  it('publishes the canonical replacement returned by a successful edit', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    omiApiPatch.mockResolvedValueOnce({
      data: { memory: memory('canonical-id', 'Canonical content', 'private') }
    })
    await act(async () => {
      const replacement = await result.current.editMemory('m1', 'Updated content')
      expect(replacement?.id).toBe('canonical-id')
    })
    expect(result.current.memories.find((m) => m.id === 'm1')).toBeUndefined()
    expect(result.current.memories.find((m) => m.id === 'canonical-id')?.content).toBe(
      'Canonical content'
    )
  })

  it('rejects an old edit after same-account reauthentication without replacing the new cache', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    let finish = (_value: unknown): void => {
      throw new Error('request not started')
    }
    omiApiPatch.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        })
    )
    await act(async () => {
      const old = result.current.editMemory('m1', 'old session draft')
      authGeneration += 1
      omiApiGet.mockResolvedValue({ data: [memory('m1', 'new session content', 'private')] })
      await result.current.refresh()
      finish({
        data: { status: 'ok', memory: memory('old-replacement', 'stale result', 'private') }
      })
      await expect(old).rejects.toThrow('sign-in changed')
    })
    expect(result.current.memories.map((m) => [m.id, m.content])).toEqual([
      ['m1', 'new session content']
    ])
  })

  it('does not roll back an unrelated successful edit when an earlier edit fails', async () => {
    omiApiGet.mockResolvedValue({ data: [memory('m1', 'first'), memory('m2', 'second')] })
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    let fail = (_error: Error): void => {
      throw new Error('request not started')
    }
    omiApiPatch.mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          fail = reject
        })
    )
    await act(async () => {
      const first = result.current.editMemory('m1', 'failed draft')
      await result.current.editMemory('m2', 'saved second')
      fail(new Error('first failed'))
      await expect(first).rejects.toThrow('first failed')
    })
    expect(result.current.memories.find((m) => m.id === 'm1')?.content).toBe('first')
    expect(result.current.memories.find((m) => m.id === 'm2')?.content).toBe('saved second')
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

  it('reverts a failed edit by id even when cache.list was re-mapped while the edit was in flight', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    let fail = (_error: Error): void => {
      throw new Error('request not started')
    }
    omiApiPatch.mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          fail = reject
        })
    )
    await act(async () => {
      const pending = result.current.editMemory('m1', 'Unsaved draft after remap')
      // Re-map cache.list into fresh cloned row objects so object identity with optimisticRow is lost
      publish((cache.list ?? []).map((m) => ({ ...m })))
      fail(new Error('edit failed'))
      await expect(pending).rejects.toThrow('edit failed')
    })
    expect(result.current.memories.find((m) => m.id === 'm1')?.content).toBe('Original content')
  })

  it('does not overwrite a newer edit on the same row when an earlier edit fails', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    let failFirst = (_error: Error): void => {
      throw new Error('first request not started')
    }
    omiApiPatch
      .mockImplementationOnce(
        () =>
          new Promise((_resolve, reject) => {
            failFirst = reject
          })
      )
      .mockResolvedValueOnce({ data: { status: 'ok' } })
    await act(async () => {
      const first = result.current.editMemory('m1', 'Stale first draft')
      await result.current.editMemory('m1', 'Newer saved content')
      failFirst(new Error('first failed'))
      await expect(first).rejects.toThrow('first failed')
    })
    expect(result.current.memories.find((m) => m.id === 'm1')?.content).toBe('Newer saved content')
  })
})

describe('useMemories — pagination and delete', () => {
  it('keeps legacy/v1/future text rows readable while evidence stays optional and inert', async () => {
    omiApiGet.mockResolvedValue({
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
        },
        { id: 'malformed', uid: 'u', content: '   ' }
      ]
    })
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
    for (const field of [
      'currency',
      'currency_band',
      'as_of',
      'belief_class',
      'half_life_days',
      'belief_computed_at'
    ]) {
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
      params: { limit: 500, offset: 500 },
      __authGeneration: authGeneration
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
    expect(omiApiDelete).toHaveBeenCalledWith('/v3/memories/m1', { __authGeneration: 0 })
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
