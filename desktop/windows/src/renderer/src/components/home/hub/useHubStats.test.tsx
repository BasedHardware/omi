// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, act, waitFor, cleanup } from '@testing-library/react'

// This suite pins the ONE cross-account path the pure-core cache tests can't reach:
// an in-place account switch (A -> B) WITHOUT this hook remounting. B must never
// DISPLAY or PERSIST account A's residual live counts. Today every switch also
// unmounts the shell, but the hook is hardened to stay correct without that.

// Controllable auth: a mutable currentUser + a captured onAuthStateChanged callback
// we fire to simulate a same-mount account switch.
const h = vi.hoisted(() => ({
  currentUser: { uid: 'A' } as { uid: string } | null,
  cb: null as ((u: { uid: string } | null) => void) | null,
  tasks: [] as { id: string }[],
  frames: 0,
  // Captured onRewindCaptured subscriber + a COUNT(*) call counter, for the
  // live-refresh / throttle assertions below.
  rewindCapturedCb: null as (() => void) | null,
  frameCountCalls: 0
}))

vi.mock('../../../lib/firebase', () => ({
  auth: {
    get currentUser() {
      return h.currentUser
    }
  },
  onAuthStateChanged: (_a: unknown, cb: (u: { uid: string } | null) => void) => {
    h.cb = cb
    return () => {
      h.cb = null
    }
  }
}))

// memories stays "loading" so that cell is null throughout — this test is about the
// two live cells (tasks/screenshots) fed by []-dep fetch effects.
vi.mock('../../../hooks/useMemories', () => ({
  useMemories: () => ({ memories: [], loading: true, error: null })
}))

vi.mock('../../../lib/actionItems', () => ({
  fetchAllActionItems: () => Promise.resolve(h.tasks)
}))

import {
  conversationsCache,
  invalidateConversationsCache,
  publishConversationsCache,
  type ConversationRow
} from '../../../lib/pageCache'
import { getCachedHubStats } from './hubStatsCache'
import { useHubStats } from './useHubStats'

beforeEach(() => {
  localStorage.clear()
  invalidateConversationsCache() // conversations cell stays null (unpublished)
  h.currentUser = { uid: 'A' }
  h.cb = null
  h.tasks = []
  h.frames = 0
  h.rewindCapturedCb = null
  h.frameCountCalls = 0
  ;(window as unknown as { omi: unknown }).omi = {
    rewindFrameCount: () => {
      h.frameCountCalls++
      return Promise.resolve(h.frames)
    },
    onTasksChanged: () => () => {},
    onRewindCaptured: (cb: () => void) => {
      h.rewindCapturedCb = cb
      return () => {
        h.rewindCapturedCb = null
      }
    }
  }
})

afterEach(() => {
  cleanup()
})

describe('useHubStats — in-place account switch (no remount)', () => {
  it('never displays or persists account A’s counts after an A→B uid swap', async () => {
    // A is signed in; its counts resolve and get cached under A.
    h.tasks = [{ id: 'a1' }, { id: 'a2' }, { id: 'a3' }] // 3
    h.frames = 5
    const { result } = renderHook(() => useHubStats())
    await waitFor(() => expect(result.current.tasks).toBe(3))
    await waitFor(() => expect(result.current.screenshots).toBe(5))
    expect(getCachedHubStats('A')).toMatchObject({ tasks: 3, screenshots: 5 })

    // B signs in on the SAME mount. B's fetches will return different numbers.
    h.tasks = [{ id: 'b1' }] // 1
    h.frames = 9
    h.currentUser = { uid: 'B' }
    act(() => h.cb?.({ uid: 'B' }))

    // Synchronously after the swap — before B's fetch resolves — B must NOT see A's
    // 3/5. The live cells reset and B's cache is empty, so both read as unknown, and
    // A's counts were NOT stamped under B.
    expect(result.current.tasks).toBeNull()
    expect(result.current.screenshots).toBeNull()
    expect(getCachedHubStats('B').tasks).toBeNull()
    expect(getCachedHubStats('B').screenshots).toBeNull()

    // Once B's own fetches land, B sees B's numbers, and only those are cached for B.
    await waitFor(() => expect(result.current.tasks).toBe(1))
    await waitFor(() => expect(result.current.screenshots).toBe(9))
    expect(getCachedHubStats('B')).toMatchObject({ tasks: 1, screenshots: 9 })
    // A's blob was overwritten by B's write (the uid stamp discards the prior owner).
    expect(getCachedHubStats('A').tasks).toBeNull()
  })

  it('resets the conversations count too on an A→B swap (not just tasks/screenshots)', async () => {
    // A's conversations feed the hub's `rows` cell (2 cloud rows). This is the cell
    // that slipped the original reset: teardown's invalidateConversationsCache does
    // NOT notify subscribeConversationsCache's observers, so only the hook's own
    // in-render reset can clear it. (No teardown is wired in this hook test, which is
    // exactly why it isolates the hook's self-reset.)
    publishConversationsCache([
      { id: 'c1', source: 'cloud' },
      { id: 'c2', source: 'cloud' }
    ] as unknown as Parameters<typeof publishConversationsCache>[0])
    const { result } = renderHook(() => useHubStats())
    await waitFor(() => expect(result.current.conversations).toBe(2))

    // B signs in on the SAME mount.
    h.currentUser = { uid: 'B' }
    act(() => h.cb?.({ uid: 'B' }))

    // The conversation count must reset to unknown (null) — never stay at A's 2 —
    // and A's 2 must not be stamped under B.
    expect(result.current.conversations).toBeNull()
    expect(getCachedHubStats('B').conversations).toBeNull()
  })
})

describe('useHubStats — live screenshot count', () => {
  it('re-reads the count when a frame is captured (does not freeze at its mount value)', async () => {
    // The reported bug: the Hub fetched the count once on mount and never again,
    // so a session left open all day showed a frozen number while capture ran.
    h.frames = 5
    const { result } = renderHook(() => useHubStats())
    await waitFor(() => expect(result.current.screenshots).toBe(5))

    // A new frame is stored while the Hub stays mounted.
    h.frames = 6
    act(() => h.rewindCapturedCb?.())
    await waitFor(() => expect(result.current.screenshots).toBe(6))
  })

  it('throttles a burst of captures instead of one COUNT(*) per frame', async () => {
    h.frames = 5
    const { result } = renderHook(() => useHubStats())
    await waitFor(() => expect(result.current.screenshots).toBe(5))
    const callsAfterMount = h.frameCountCalls

    // A rapid burst of stored frames within one throttle window: only the leading
    // edge re-reads synchronously; the rest collapse into a single pending trailing
    // read, so this is not one COUNT(*) per captured frame.
    act(() => {
      h.rewindCapturedCb?.()
      h.rewindCapturedCb?.()
      h.rewindCapturedCb?.()
    })
    expect(h.frameCountCalls).toBe(callsAfterMount + 1)
  })
})

describe('useHubStats — conversation count', () => {
  const rows = (n: number): ConversationRow[] =>
    Array.from({ length: n }, (_, i) => ({
      id: `c${i}`,
      title: 't',
      subtitle: '',
      preview: '',
      source: 'cloud',
      sortAt: i
    }))
  const next = { offset: 60, limit: 50, overlaps: true }

  it.each([
    ['more pages to read', 60, next, true],
    ['every page read', 350, null, false],
    ['a full page of unknown completeness', 100, undefined, true],
    ['a short snapshot', 5, undefined, false]
  ])('%s', (_name, count, nextPage, atLeast) => {
    const { result } = renderHook(() => useHubStats())
    act(() => {
      conversationsCache.next = nextPage
      publishConversationsCache(rows(count))
    })
    expect(result.current.conversations).toBe(count)
    expect(result.current.conversationsAtLeast).toBe(atLeast)
  })
})
