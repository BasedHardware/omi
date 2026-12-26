// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import type { KnowledgeGraph } from '../../../shared/types'

const { auth, listeners } = vi.hoisted(() => ({
  auth: { currentUser: null as { uid: string } | null },
  listeners: new Set<(user: unknown) => void>()
}))
vi.mock('../lib/firebase', () => ({
  auth,
  onAuthStateChanged: (_: unknown, fn: (user: unknown) => void) => {
    listeners.add(fn)
    return () => listeners.delete(fn)
  }
}))
const fetchGraph = vi.fn<() => Promise<KnowledgeGraph>>()
const rebuildGraph = vi.fn<() => Promise<unknown>>()
vi.mock('../lib/knowledgeGraphClient', () => ({
  fetchKnowledgeGraph: () => fetchGraph(),
  rebuildKnowledgeGraph: () => rebuildGraph()
}))

import { useKnowledgeGraph } from './useKnowledgeGraph'
import { reconcileAccountForSignIn, teardownUserData } from '../lib/authTeardown'
import { addUserNode, getOnboardingGraph } from '../lib/onboardingGraph'
import { cache } from '../lib/knowledgeGraphCache'

const graphOf = (id: string): KnowledgeGraph => ({
  nodes: [{ id, label: id, nodeType: 'concept', aliases: [], memoryIds: [] }],
  edges: []
})
const never = (): Promise<KnowledgeGraph> => new Promise(() => {})
/** The next sign-in, with the local clean-up that belongs to it. */
async function nextSession(uid: string): Promise<void> {
  await teardownUserData(auth.currentUser?.uid ?? null, 'sign-out')
  auth.currentUser = { uid }
  await reconcileAccountForSignIn(uid)
  listeners.forEach((fn) => fn(auth.currentUser))
}

beforeEach(async () => {
  localStorage.clear()
  fetchGraph.mockReset().mockImplementation(never)
  rebuildGraph.mockReset().mockResolvedValue({})
  await nextSession('one')
})
afterEach(cleanup)

describe('useKnowledgeGraph and the session', () => {
  it('starts empty in a new session', async () => {
    fetchGraph.mockResolvedValue(graphOf('first'))
    const first = renderHook(() => useKnowledgeGraph())
    await waitFor(() => expect(first.result.current.graph).toEqual(graphOf('first')))
    first.unmount()
    await nextSession('two')
    fetchGraph.mockImplementation(never)
    const { result } = renderHook(() => useKnowledgeGraph())
    expect(result.current.graph).toBeNull()
    expect(result.current.loading).toBe(true)
  })

  it('does not keep an answer that arrives after its session', async () => {
    fetchGraph.mockResolvedValue(graphOf('first'))
    const first = renderHook(() => useKnowledgeGraph())
    await waitFor(() => expect(first.result.current.loading).toBe(false))
    let answer = (_: KnowledgeGraph): void => {}
    fetchGraph.mockReturnValue(new Promise((r) => (answer = r)))
    const late = first.result.current.refetch()
    first.unmount()
    await nextSession('two')
    await act(async () => {
      answer(graphOf('late'))
      await late
    })
    fetchGraph.mockImplementation(never)
    expect(renderHook(() => useKnowledgeGraph()).result.current.graph).toBeNull()
  })

  it('shows nothing cached while the session is still being set up', async () => {
    cache.graph = graphOf('first')
    cache.loaded = true
    auth.currentUser = { uid: 'two' }
    const { result } = renderHook(() => useKnowledgeGraph())
    expect(result.current.graph).toBeNull()
    expect(result.current.loading).toBe(true)
  })

  it('shows and keeps no first answer that arrives after its session', async () => {
    let answer = (_: KnowledgeGraph): void => {}
    fetchGraph.mockReturnValue(new Promise((r) => (answer = r)))
    const { result } = renderHook(() => useKnowledgeGraph())
    await waitFor(() => expect(fetchGraph).toHaveBeenCalled())
    auth.currentUser = { uid: 'two' } // not announced yet
    await act(async () => answer(graphOf('late')))
    expect(result.current.graph).toBeNull()
    expect(cache.graph).toBeNull()
  })

  it('forgets the graph when the session ends, before the local clean-up', async () => {
    fetchGraph.mockResolvedValue(graphOf('first'))
    const { result } = renderHook(() => useKnowledgeGraph())
    await waitFor(() => expect(result.current.graph).not.toBeNull())
    auth.currentUser = null
    act(() => listeners.forEach((fn) => fn(null)))
    expect(result.current.graph).toBeNull()
    expect(cache.graph).toBeNull()
  })

  it('adopts no rebuilt graph whose last answer arrives after the session', async () => {
    fetchGraph.mockResolvedValue({ nodes: [], edges: [] })
    const { result } = renderHook(() => useKnowledgeGraph())
    await waitFor(() => expect(result.current.loading).toBe(false))
    vi.useFakeTimers()
    try {
      fetchGraph.mockImplementation(async () => {
        auth.currentUser = { uid: 'two' }
        return graphOf('late')
      })
      let done = Promise.resolve()
      act(() => void (done = result.current.rebuild()))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000)
        await done
      })
      expect(result.current.graph).toEqual({ nodes: [], edges: [] })
    } finally {
      vi.useRealTimers()
    }
  })

  it('empties and loads again in place when the session changes', async () => {
    fetchGraph.mockResolvedValue(graphOf('first'))
    const { result } = renderHook(() => useKnowledgeGraph())
    await waitFor(() => expect(result.current.graph).toEqual(graphOf('first')))
    fetchGraph.mockImplementation(never)
    await act(() => nextSession('two'))
    expect(result.current.graph).toBeNull()
    expect(result.current.loading).toBe(true)
    expect(fetchGraph).toHaveBeenCalledTimes(2)
  })

  it('ends a rebuild with its session', async () => {
    fetchGraph.mockResolvedValue(graphOf('first'))
    const { result } = renderHook(() => useKnowledgeGraph())
    await waitFor(() => expect(result.current.graph).not.toBeNull())
    vi.useFakeTimers()
    try {
      let done = Promise.resolve()
      act(() => void (done = result.current.rebuild()))
      await act(() => vi.advanceTimersByTimeAsync(2000))
      const before = fetchGraph.mock.calls.length
      fetchGraph.mockResolvedValue(graphOf('late'))
      auth.currentUser = { uid: 'two' } // not announced yet
      await act(async () => {
        await vi.advanceTimersByTimeAsync(90_000)
        await done
      })
      expect(fetchGraph).toHaveBeenCalledTimes(before)
      expect(result.current.graph).not.toEqual(graphOf('late'))
    } finally {
      vi.useRealTimers()
    }
  })
})

it('forgets the map drawn during the set-up with the other local data', async () => {
  const omi = { localGraphUpsert: async () => graphOf('user') }
  ;(window as unknown as { omi: unknown }).omi = omi
  await addUserNode('Name')
  expect(getOnboardingGraph().nodes).toHaveLength(1)
  await teardownUserData('one', 'sign-out')
  expect(getOnboardingGraph().nodes).toEqual([])
})
