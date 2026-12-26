// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, act, cleanup } from '@testing-library/react'

// C9: the backend binds PATCH /v3/memories/{id} and /v3/memories/{id}/visibility
// `value` as a QUERY param (a plain `value: str` function arg — see edit_memory /
// update_memory_visibility in backend/routers/memories.py), not a JSON body. Mac
// sends `{value}` as a body and may 422 in production; these tests pin the
// query-param form so a future edit can't silently regress to Mac's shape.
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

const auth = vi.hoisted(() => ({ currentUser: null as { uid: string } | null }))
vi.mock('../lib/firebase', () => ({ auth, onAuthStateChanged: () => () => {} }))

import { useMemories, type Memory } from './useMemories'
import { reconcileAccountForSignIn } from '../lib/authTeardown'
import { cache, publish, resetMemoriesCache, subscribers } from '../lib/memoriesCache'
import { captureSession, endSessions } from '../lib/ownerGuard'

const memory = (id: string, content: string, visibility?: string): unknown => ({
  id,
  uid: 'u',
  content,
  visibility,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z'
})

beforeEach(async () => {
  auth.currentUser = { uid: 'A' }
  await reconcileAccountForSignIn('A')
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
      await result.current.createMemory('Added memory', { category: 'manual' }, captureSession())
    })
    expect(omiApiPost).toHaveBeenCalledWith(
      '/v3/memories',
      { content: 'Added memory', category: 'manual' },
      { __canSend: expect.any(Function) }
    )
  })

  it('createMemory is never sent, or sent again, for the next account', async () => {
    const { result } = renderHook(() => useMemories())
    omiApiPost.mockImplementation(async (_path, _body, o: { __canSend: () => boolean }) => {
      expect(o.__canSend()).toBe(true)
      auth.currentUser = { uid: 'B' }
      expect(o.__canSend()).toBe(false)
      return { data: {} }
    })
    omiApiGet.mockClear()
    await act(async () => {
      await result.current.createMemory('Only for A', undefined, captureSession())
    })
    expect(omiApiPost).toHaveBeenCalledTimes(1)
    expect(omiApiGet).not.toHaveBeenCalled()
  })

  it('createMemory does not fail when the memory is saved and only the reload fails', async () => {
    const { result } = renderHook(() => useMemories())
    omiApiPost.mockResolvedValue({ data: {} })
    omiApiGet.mockRejectedValue(new Error('offline'))
    await act(async () => {
      await result.current.createMemory('Saved', undefined, captureSession())
    })
  })

  it('editMemory sends the new content as a query param, not a JSON body', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })

    await act(async () => {
      await result.current.editMemory('m1', 'Updated content', captureSession())
    })

    expect(omiApiPatch).toHaveBeenCalledTimes(1)
    const [path, body, config] = omiApiPatch.mock.calls[0]
    expect(path).toBe('/v3/memories/m1')
    expect(body).toBeNull() // never a {value} JSON body — that's Mac's 422-prone shape
    expect(config).toEqual({
      params: { value: 'Updated content' },
      __canSend: expect.any(Function)
    })
  })

  it('setMemoryVisibility sends the new value as a query param on the /visibility route', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })

    await act(async () => {
      await result.current.setMemoryVisibility('m1', 'public', captureSession())
    })

    expect(omiApiPatch).toHaveBeenCalledTimes(1)
    const [path, body, config] = omiApiPatch.mock.calls[0]
    expect(path).toBe('/v3/memories/m1/visibility')
    expect(body).toBeNull()
    expect(config).toEqual({ params: { value: 'public' }, __canSend: expect.any(Function) })
  })

  it('a change is never sent, or sent again, for the next account', async () => {
    const { result } = renderHook(() => useMemories())
    omiApiPatch.mockImplementation(async (_path, _body, o: { __canSend: () => boolean }) => {
      auth.currentUser = { uid: 'A' }
      expect(o.__canSend()).toBe(true)
      auth.currentUser = { uid: 'B' }
      expect(o.__canSend()).toBe(false)
    })
    await act(async () => {
      await result.current.editMemory('m1', 'Only for A', captureSession())
      auth.currentUser = { uid: 'A' }
      await result.current.setMemoryVisibility('m1', 'public', captureSession())
    })
    expect(omiApiPatch).toHaveBeenCalledTimes(2)
  })

  it('reverts the local cache and rethrows when the edit request fails', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    omiApiPatch.mockRejectedValueOnce(new Error('network down'))

    await expect(
      act(async () => {
        await result.current.editMemory('m1', 'This will not stick', captureSession())
      })
    ).rejects.toThrow('network down')

    expect(result.current.memories.find((m) => m.id === 'm1')?.content).toBe('Original content')
  })

  it('changes nothing on screen, on disk or on the server for a session that is over', async () => {
    const { result } = renderHook(() => useMemories())
    await act(() => result.current.refresh())
    const sameOwner = captureSession()
    await act(async () => endSessions()())
    act(() => publish([memory('m1', 'Of the next session')] as never))
    await act(async () => {
      await expect(result.current.editMemory('m1', 'Old draft', sameOwner)).rejects.toThrow()
      await expect(result.current.setMemoryVisibility('m1', 'public', sameOwner)).rejects.toThrow()
    })
    expect(omiApiPatch).not.toHaveBeenCalled()
    expect(result.current.memories.map((m) => m.content)).toEqual(['Of the next session'])
    expect(localStorage.getItem('omi.cache.memories.A')).not.toContain('Old draft')
  })

  // A sign-out keeps the stored uid, so that alone cannot tell that the list was cleared.
  it.each(['an edit', 'a delete'])(
    'brings nothing back when %s fails after a sign-out',
    async (what) => {
      const { result } = renderHook(() => useMemories())
      await act(() => result.current.refresh())
      let fail = (_: Error): void => {}
      const pending = (): Promise<never> => new Promise((_, reject) => (fail = reject))
      omiApiPatch.mockImplementation(pending)
      omiApiDelete.mockImplementation(pending)
      const session = captureSession()
      let done: Promise<unknown> = Promise.resolve()
      await act(async () => {
        const picked = { id: 'm1', content: 'Original content' }
        done =
          what === 'an edit'
            ? result.current.editMemory('m1', 'New', session).catch(() => {})
            : result.current.deleteMemory(picked, session)
        await new Promise((r) => setTimeout(r, 5))
      })
      const signOutOver = endSessions()
      auth.currentUser = null
      act(() => resetMemoriesCache())
      localStorage.removeItem('omi.cache.memories.A')
      await act(async () => {
        fail(new Error('offline'))
        await done
      })
      signOutOver()
      expect(localStorage.getItem('omi.lastSignedInUid')).toBe('A')
      expect(result.current.memories).toEqual([])
      expect(localStorage.getItem('omi.cache.memories.A')).toBeNull()
    }
  )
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
      params: { limit: 500, offset: 500 },
      __canSend: expect.any(Function)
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

  /** The hook with a loaded list; every later request answers as the test says. */
  async function loaded() {
    omiApiGet.mockImplementation(fakeBackend(3))
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    omiApiGet.mockClear()
    const ids = (): string[] => result.current.memories.map((m) => m.id)
    const del = async (content = 'c1', sameOwner = () => true): Promise<unknown> => {
      let answer: unknown
      await act(async () => {
        answer = await result.current.deleteMemory({ id: 'm1', content }, sameOwner)
      })
      return answer
    }
    return { result, ids, del }
  }

  it('deleteMemory hides the row at once and keeps it away once confirmed', async () => {
    const { ids, del } = await loaded()
    omiApiDelete.mockImplementation(async () => {
      expect(cache.list?.map((m) => m.id)).toEqual(['m0', 'm2'])
      publish([...(cache.list ?? []), memory('m1', 'c1') as Memory]) // a reload in between
    })
    expect(await del()).toEqual({ outcome: 'deleted' })
    expect(omiApiDelete).toHaveBeenCalledWith('/v3/memories/m1', expect.anything())
    expect(ids()).toEqual(['m0', 'm2'])
  })

  it('deleteMemory leaves a text alone that is no longer the one on screen', async () => {
    const { ids, del } = await loaded()
    act(() => publish((cache.list ?? []).map((m) => ({ ...m, content: 'older text' }))))
    expect(await del('older text')).toMatchObject({ outcome: 'changed' })
    expect(omiApiDelete).not.toHaveBeenCalled()
    expect(ids()).toEqual(['m0', 'm1', 'm2'])
    expect(cache.list?.[1].content).toBe('c1') // what the server has now
  })

  it('deleteMemory puts only its own row back when it is refused', async () => {
    const { ids, del } = await loaded()
    omiApiDelete.mockImplementation(async () => {
      publish([memory('new', 'added meanwhile') as Memory, ...(cache.list ?? [])])
      throw { response: { status: 400 } }
    })
    expect(await del()).toEqual({ outcome: 'failed', reason: 'HTTP 400' })
    expect(ids().sort()).toEqual(['m0', 'm1', 'm2', 'new'])
  })

  it('deleteMemory shows a refused row once when a reload brought it back already', async () => {
    const { ids, del } = await loaded()
    omiApiDelete.mockImplementation(async () => {
      publish([...(cache.list ?? []), memory('m1', 'c1') as Memory])
      throw { response: { status: 400 } }
    })
    await del()
    expect(ids().sort()).toEqual(['m0', 'm1', 'm2'])
  })

  it('deleteMemory does not put the row into the list of the next account', async () => {
    const { ids, del } = await loaded()
    omiApiDelete.mockImplementation(async () => {
      auth.currentUser = { uid: 'B' }
      localStorage.setItem('omi.lastSignedInUid', 'B')
      publish([memory('b1', 'Only in B') as Memory])
      throw { response: { status: 400 } }
    })
    await del('c1', captureSession())
    expect(ids()).toEqual(['b1'])
  })

  it.each([true, false])('after a lost answer the server decides (there: %s)', async (there) => {
    const { ids, del } = await loaded()
    omiApiDelete.mockImplementation(async () => {
      if (!there) omiApiGet.mockImplementation(fakeBackend(1))
      throw new Error('Network Error')
    })
    expect(await del()).toEqual({ outcome: 'unclear', reason: 'Network Error' })
    expect(ids()).toEqual(there ? ['m0', 'm1', 'm2'] : ['m0'])
    expect(omiApiDelete).toHaveBeenCalledTimes(1)
  })

  it('deleteMemory shows the row again when it cannot be looked up', async () => {
    const { ids, del } = await loaded()
    omiApiGet.mockRejectedValue(new Error('offline'))
    expect(await del()).toEqual({ outcome: undefined, reason: 'offline' })
    expect(ids()).toEqual(['m0', 'm1', 'm2'])
  })

  it('deleteMemory asks before every request whether the person who clicked is still there', async () => {
    const { del } = await loaded()
    let there = true
    await del('c1', () => there)
    const options = [omiApiGet.mock.calls[0][1], omiApiDelete.mock.calls[0][1]] as {
      __canSend: () => boolean
    }[]
    expect(options.map((o) => o.__canSend())).toEqual([true, true])
    there = false
    expect(options.map((o) => o.__canSend())).toEqual([false, false])
  })

  it('deleteMemory neither sends nor hides anything once that person is gone', async () => {
    const { ids, del } = await loaded()
    const shown = vi.fn()
    subscribers.add(shown)
    expect(await del('c1', () => false)).toEqual({})
    subscribers.delete(shown)
    expect(shown).not.toHaveBeenCalled()
    expect(omiApiGet).not.toHaveBeenCalled()
    expect(omiApiDelete).not.toHaveBeenCalled()
    expect(ids()).toEqual(['m0', 'm1', 'm2'])
  })
})

// While another account signs in, the stored uid still names the previous one for a moment.
// A list read then would be the next account's, stored as the previous one's.
describe('useMemories — refresh belongs to the account that asked', () => {
  const snapshot = (): string => localStorage.getItem('omi.cache.memories.A') ?? ''

  it('reads nothing while this device is still being switched to another account', async () => {
    const { result } = renderHook(() => useMemories())
    await act(async () => {
      await result.current.refresh()
    })
    omiApiGet.mockClear()
    auth.currentUser = { uid: 'B' }
    await act(async () => {
      await result.current.refresh()
    })
    expect(omiApiGet).not.toHaveBeenCalled()
  })

  it('drops a list when the account changes on its last page, and sends no retry', async () => {
    const { result } = renderHook(() => useMemories())
    type Config = { __canSend: () => boolean; params: { offset?: number } }
    omiApiGet.mockImplementation(async (_path, o: Config) => {
      expect(o.__canSend()).toBe(true)
      if (!o.params.offset) return { data: [memory('b1', 'Only in B')] }
      auth.currentUser = { uid: 'B' }
      expect(o.__canSend()).toBe(false)
      return { data: [] }
    })
    await act(async () => {
      await result.current.refresh()
    })
    expect(snapshot()).not.toContain('Only in B')
    expect(result.current.memories.some((m) => m.id === 'b1')).toBe(false)
  })

  it('does not store its list once the stored uid names another account', async () => {
    const { result } = renderHook(() => useMemories())
    omiApiGet.mockImplementation(async (_path, o: { params: { offset?: number } }) => {
      if (!o.params.offset) return { data: [memory('a1', 'Only in A')] }
      localStorage.setItem('omi.lastSignedInUid', 'B')
      return { data: [] }
    })
    await act(async () => {
      await result.current.refresh()
    })
    expect(localStorage.getItem('omi.cache.memories.B')).toBeNull()
  })

  it('ends quietly on a change, and still reports an error to the same account', async () => {
    const { result } = renderHook(() => useMemories())
    omiApiGet.mockRejectedValue(new Error('offline'))
    await act(async () => {
      await expect(result.current.refresh()).rejects.toThrow('offline')
    })
    omiApiGet.mockImplementation(async () => {
      auth.currentUser = null
      throw new Error('HTTP 401')
    })
    await act(async () => {
      await result.current.refresh()
    })
  })

  it('does not store the first list of the page under the previous account', async () => {
    resetMemoriesCache()
    omiApiGet.mockImplementation(async () => {
      auth.currentUser = { uid: 'B' }
      return { data: [memory('b1', 'Only in B')] }
    })
    renderHook(() => useMemories())
    await act(async () => {})
    expect(omiApiGet).toHaveBeenCalled()
    expect(snapshot()).not.toContain('Only in B')
  })
})
