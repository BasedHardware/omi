import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import type { Memory } from '../hooks/useMemories'

const omiApiGet = vi.fn()
const omiApiDelete = vi.fn()
vi.mock('./apiClient', () => ({
  omiApi: {
    get: (...args: unknown[]) => omiApiGet(...args),
    delete: (...args: unknown[]) => omiApiDelete(...args)
  }
}))

import {
  fetchAllMemories,
  fetchAllMemoriesPaged,
  nextMemoryCursor,
  deleteMemoriesPaced
} from './memoriesBulk'

function page(ids: string[]): { data: Partial<Memory>[] } {
  return { data: ids.map((id) => ({ id, uid: 'u', content: id, created_at: '', updated_at: '' })) }
}

const served = (id: string, content = id): Memory => ({ ...page([id]).data[0], content }) as Memory
const picks = (...ids: string[]): Memory[] => ids.map((id) => served(id))
const serve = (...list: Memory[]): void => {
  omiApiGet.mockImplementation(async (_path: string, o: { params: { offset?: number } }) => ({
    data: o.params.offset ? [] : list
  }))
}

beforeEach(() => {
  omiApiGet.mockReset()
  omiApiDelete.mockReset()
})

// Fakes GET /v3/memories: hard page cap 500, no first-page expansion.
function fakeBackend(
  total: number
): (
  path: string,
  config: { params: { limit: number; offset: number } }
) => Promise<{ data: Partial<Memory>[] }> {
  return async (_path, config) => {
    const { limit, offset } = config.params
    const effectiveLimit = Math.min(limit, 500)
    const end = Math.min(offset + effectiveLimit, total)
    if (offset >= total) return page([])
    return page(Array.from({ length: end - offset }, (_, i) => `m${offset + i}`))
  }
}

describe('fetchAllMemories', () => {
  it('fetches all 1200 memories in 500-row strides', async () => {
    omiApiGet.mockImplementation(fakeBackend(1200))

    const all = await fetchAllMemories()

    expect(all).toHaveLength(1200)
    expect(all.some((m) => m.id === 'm1199')).toBe(true)
    expect(omiApiGet).toHaveBeenCalledWith('/v3/memories', { params: { limit: 500, offset: 0 } })
    expect(omiApiGet).toHaveBeenCalledWith('/v3/memories', {
      params: { limit: 500, offset: 500 }
    })
    expect(omiApiGet).toHaveBeenCalledWith('/v3/memories', {
      params: { limit: 500, offset: 1000 }
    })
  })

  it('pages a large account without small hops', async () => {
    omiApiGet.mockImplementation(fakeBackend(2500))

    const all = await fetchAllMemories()

    expect(all).toHaveLength(2500)
    expect(omiApiGet.mock.calls.length).toBeLessThan(8)
    expect(omiApiGet).toHaveBeenCalledWith('/v3/memories', {
      params: { limit: 500, offset: 2000 }
    })
  })

  it('dedupes by id and stops once a full page adds nothing new (server ignoring offset)', async () => {
    const ids = Array.from({ length: 200 }, (_, i) => `id${i}`)
    omiApiGet.mockResolvedValueOnce(page(ids)).mockResolvedValueOnce(page(ids))

    const all = await fetchAllMemories()

    expect(all).toHaveLength(200)
    expect(omiApiGet).toHaveBeenCalledTimes(2)
  })

  it('throws when the server truncates a cursor page without a continuation', async () => {
    omiApiGet
      .mockResolvedValueOnce({
        ...page(['history-1']),
        headers: { 'x-omi-memory-next-cursor': 'cursor-1' }
      })
      // Budget-truncated mid-walk: rows arrive but no continuation cursor is
      // returned, so the pager re-requests the SAME cursor…
      .mockResolvedValueOnce({
        ...page(['history-2']),
        headers: { 'x-omi-list-truncated': 'true' }
      })
      // …and gets the identical page back (zero new ids). That natural break
      // must surface as an error, not a silently partial export/purge.
      .mockResolvedValueOnce({
        ...page(['history-2']),
        headers: { 'x-omi-list-truncated': 'true' }
      })

    await expect(fetchAllMemoriesPaged()).rejects.toThrow(
      'Memory list was truncated by the server read budget; result may be incomplete'
    )
  })

  it('still resolves when an offset-mode truncation is followed by a complete page', async () => {
    omiApiGet
      .mockResolvedValueOnce({
        ...page(['m0']),
        headers: { 'x-omi-list-truncated': 'true' }
      })
      .mockResolvedValueOnce(page(['m1']))
      .mockResolvedValueOnce({ data: [] })

    const all = await fetchAllMemories()

    // Offset mode recovers from a budget-truncated page by advancing by the
    // rows it did receive; only a truncated FINAL response is fatal.
    expect(all.map((m) => m.id)).toEqual(['m0', 'm1'])
  })

  it('parses the memory cursor header case-insensitively', () => {
    expect(nextMemoryCursor({ headers: { 'X-OMI-MEMORY-NEXT-CURSOR': 'next' }, data: [] })).toBe(
      'next'
    )
  })
})

// A 429 pause is a normal part of any real bulk delete here, and Retry-After is
// measured in tens of seconds, so the pause has to stay cancellable.
describe('deleteMemoriesPaced Stop responsiveness', () => {
  const RETRY_AFTER_S = 30
  const rateLimited = (): unknown => ({
    response: { status: 429, headers: { 'retry-after': String(RETRY_AFTER_S) } }
  })

  beforeEach(() => {
    vi.useFakeTimers()
    serve(...picks('a', 'b'))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('does not delete one more memory when Stop is pressed during a rate-limit pause', async () => {
    // First attempt on 'a' is rate-limited; every later attempt would succeed.
    omiApiDelete.mockRejectedValueOnce(rateLimited()).mockResolvedValue({ data: {} })
    let stop = false
    const onResult = vi.fn()

    const run = deleteMemoriesPaced(picks('a', 'b'), onResult, () => stop)

    await vi.advanceTimersByTimeAsync(250) // first slice of the pause
    stop = true
    await vi.advanceTimersByTimeAsync(250) // next slice observes the Stop
    const tally = await run

    // Only the initial attempt on 'a' ever reached the server.
    expect(omiApiDelete).toHaveBeenCalledTimes(1)
    expect(omiApiDelete).toHaveBeenCalledWith('/v3/memories/a', expect.anything())
    // 'a' was cancelled mid-retry, so it is neither deleted nor failed, and its
    // row must not be dropped from the UI.
    expect(tally).toEqual({ deleted: 0, failed: 0, changed: 0, unclear: 0, firstError: undefined })
    expect(onResult).not.toHaveBeenCalled()
  })

  it('ends the rate-limit pause within a poll interval instead of serving it out', async () => {
    omiApiDelete.mockRejectedValueOnce(rateLimited()).mockResolvedValue({ data: {} })
    let stop = false
    let settled = false

    const run = deleteMemoriesPaced(
      picks('a'),
      () => {},
      () => stop
    )
    void run.then(() => {
      settled = true
    })

    // Prove the run actually reached the 429 pause before advancing any timer,
    // so the assertions below cannot pass on mock-flush ordering alone.
    await vi.advanceTimersByTimeAsync(0)
    expect(omiApiDelete).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(250)
    expect(settled).toBe(false) // still waiting out the 429, as it should be
    stop = true

    await vi.advanceTimersByTimeAsync(250)
    expect(settled).toBe(true) // returned on the next slice, not after 30s

    await run
  })

  it('returns without serving the pacing tail when Stop is already set', async () => {
    omiApiDelete.mockResolvedValue({ data: {} })
    let stop = false
    let settled = false

    const run = deleteMemoriesPaced(
      picks('a', 'b'),
      () => {
        stop = true // user hits Stop the moment the first row disappears
      },
      () => stop
    )
    void run.then(() => {
      settled = true
    })

    // Stop is already set when the tail begins, so no tail timer is ever
    // scheduled and the run settles without virtual time passing at all.
    await vi.advanceTimersByTimeAsync(0)
    expect(settled).toBe(true)
    expect(vi.getTimerCount()).toBe(0)

    const tally = await run
    expect(omiApiDelete).toHaveBeenCalledTimes(1)
    expect(tally).toEqual({ deleted: 1, failed: 0, changed: 0, unclear: 0, firstError: undefined })
  })

  it('cuts the pacing tail short when Stop lands after the wait has begun', async () => {
    omiApiDelete.mockResolvedValue({ data: {} })
    let stop = false
    let settled = false

    const run = deleteMemoriesPaced(
      picks('a', 'b'),
      () => {},
      () => stop
    )
    void run.then(() => {
      settled = true
    })

    await vi.advanceTimersByTimeAsync(250) // tail underway, Stop not yet pressed
    expect(settled).toBe(false)
    stop = true

    await vi.advanceTimersByTimeAsync(250) // next slice observes it
    expect(settled).toBe(true) // not after the full 1100ms

    const tally = await run
    expect(omiApiDelete).toHaveBeenCalledTimes(1) // 'b' never attempted
    expect(tally).toEqual({ deleted: 1, failed: 0, changed: 0, unclear: 0, firstError: undefined })
  })

  // A caller with no `shouldStop` keeps a single unsliced timer rather than
  // polling it can never use. Two ids are
  // used (not one) so the pacing wait between them still fires: the tail wait
  // after the *last* id is skipped entirely (see the pacing-tail describe
  // block below), so a single-id fixture would no longer exercise this timer.
  it('does not slice its waits for a caller that passes no shouldStop', async () => {
    omiApiDelete.mockResolvedValue({ data: {} })
    const setTimeoutSpy = vi.spyOn(globalThis, 'setTimeout')

    const run = deleteMemoriesPaced(picks('a', 'b'), () => {})
    await vi.advanceTimersByTimeAsync(1100)
    await run

    expect(setTimeoutSpy).toHaveBeenCalledTimes(1) // one 1100ms wait between ids, not five slices
    expect(setTimeoutSpy).toHaveBeenCalledWith(expect.any(Function), 1100)
  })

  it('still deletes every id and paces between them when Stop is never pressed', async () => {
    omiApiDelete.mockResolvedValue({ data: {} })
    const onResult = vi.fn()

    const run = deleteMemoriesPaced(picks('a', 'b'), onResult, () => false)
    await vi.advanceTimersByTimeAsync(1100 * 2 + 250)
    const tally = await run

    expect(omiApiDelete).toHaveBeenCalledTimes(2)
    expect(tally).toEqual({ deleted: 2, failed: 0, changed: 0, unclear: 0, firstError: undefined })
    expect(onResult).toHaveBeenNthCalledWith(
      1,
      'a',
      'deleted',
      { deleted: 1, failed: 0, changed: 0, unclear: 0 },
      served('a')
    )
    expect(onResult).toHaveBeenNthCalledWith(
      2,
      'b',
      'deleted',
      { deleted: 2, failed: 0, changed: 0, unclear: 0 },
      served('b')
    )
  })

  it('waits out a rate limit and completes when the user lets it run', async () => {
    omiApiDelete.mockRejectedValueOnce(rateLimited()).mockResolvedValue({ data: {} })

    const run = deleteMemoriesPaced(
      picks('a'),
      () => {},
      () => false
    )
    await vi.advanceTimersByTimeAsync(RETRY_AFTER_S * 1000 + 1100 + 250)
    const tally = await run

    expect(omiApiDelete).toHaveBeenCalledTimes(2) // rate-limited, then retried
    expect(tally).toEqual({ deleted: 1, failed: 0, changed: 0, unclear: 0, firstError: undefined })
  })
})

// The 1100ms pacing wait exists to space out *requests*. After the last id
// there is no next request, so serving it only delays the caller (e.g.
// Memories.tsx's setDeleting(false) / completion toast) by ~1.1s for no
// reason. This applies regardless of whether the caller passes shouldStop.
describe('deleteMemoriesPaced trailing pacing wait', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    serve(...picks('a', 'b'))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('does not pace after the only (and last) id for a caller with no shouldStop', async () => {
    omiApiDelete.mockResolvedValue({ data: {} })
    const setTimeoutSpy = vi.spyOn(globalThis, 'setTimeout')
    let settled = false

    const run = deleteMemoriesPaced(picks('a'), () => {})
    void run.then(() => {
      settled = true
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(settled).toBe(true) // no 1.1s tail wait after the last id
    expect(setTimeoutSpy).not.toHaveBeenCalled()

    const tally = await run
    expect(omiApiDelete).toHaveBeenCalledTimes(1)
    expect(tally).toEqual({ deleted: 1, failed: 0, changed: 0, unclear: 0, firstError: undefined })
  })

  it('does not pace after the only (and last) id when the caller passes shouldStop', async () => {
    omiApiDelete.mockResolvedValue({ data: {} })
    let settled = false

    const run = deleteMemoriesPaced(
      picks('a'),
      () => {},
      () => false
    )
    void run.then(() => {
      settled = true
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(settled).toBe(true) // no 1.1s tail wait after the last id

    const tally = await run
    expect(tally).toEqual({ deleted: 1, failed: 0, changed: 0, unclear: 0, firstError: undefined })
  })

  it('paces between ids but skips the tail wait after the last one', async () => {
    omiApiDelete.mockResolvedValue({ data: {} })
    const onResult = vi.fn()
    let settled = false

    const run = deleteMemoriesPaced(picks('a', 'b'), onResult, () => false)
    void run.then(() => {
      settled = true
    })

    // Only the wait between 'a' and 'b' should exist. If the trailing wait
    // after 'b' were still served, 1100ms would not be enough to settle.
    await vi.advanceTimersByTimeAsync(1100)
    expect(settled).toBe(true)

    const tally = await run
    expect(omiApiDelete).toHaveBeenCalledTimes(2)
    expect(tally).toEqual({ deleted: 2, failed: 0, changed: 0, unclear: 0, firstError: undefined })
    expect(onResult).toHaveBeenNthCalledWith(
      1,
      'a',
      'deleted',
      { deleted: 1, failed: 0, changed: 0, unclear: 0 },
      served('a')
    )
    expect(onResult).toHaveBeenNthCalledWith(
      2,
      'b',
      'deleted',
      { deleted: 2, failed: 0, changed: 0, unclear: 0 },
      served('b')
    )
  })
})

describe('deleteMemoriesPaced looks again before every delete', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    serve(...picks('a', 'b'))
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  const deletedPaths = (): unknown[] => omiApiDelete.mock.calls.map((c) => c[0])
  const status = (code: number): unknown => ({ response: { status: code } })

  it('leaves a memory alone that was rewritten while the one before it was deleted', async () => {
    omiApiDelete.mockImplementation(async () => serve(served('b', 'new text')))
    const onResult = vi.fn()
    const run = deleteMemoriesPaced(picks('a', 'b'), onResult)
    await vi.runAllTimersAsync()
    expect(await run).toEqual({
      deleted: 1,
      failed: 0,
      changed: 1,
      unclear: 0,
      firstError: undefined
    })
    expect(deletedPaths()).toEqual(['/v3/memories/a'])
    expect(onResult.mock.calls[1]).toEqual([
      'b',
      'changed',
      { deleted: 1, failed: 0, changed: 1, unclear: 0 },
      served('b', 'new text')
    ])
  })

  it('leaves a memory alone that was rewritten during a rate-limit pause', async () => {
    omiApiDelete.mockImplementationOnce(async () => {
      serve(served('a', 'new text'))
      throw status(429)
    })
    const run = deleteMemoriesPaced(picks('a'), () => {})
    await vi.runAllTimersAsync()
    expect((await run).changed).toBe(1)
    expect(omiApiDelete).toHaveBeenCalledTimes(1)
  })

  // Only a 429 proves that nothing happened. Anything else ends with this one try.
  it.each([
    [400, 'failed'],
    [409, 'failed'],
    [500, 'unclear'],
    [503, 'unclear']
  ])('does not try again after a %i, calls it %s and goes on', async (code, outcome) => {
    omiApiDelete.mockRejectedValueOnce(status(code)).mockResolvedValue({})
    const onResult = vi.fn()
    const run = deleteMemoriesPaced(picks('a', 'b'), onResult)
    await vi.runAllTimersAsync()
    expect(await run).toMatchObject({ deleted: 1, [outcome]: 1, firstError: `HTTP ${code}` })
    expect(onResult.mock.calls.map((c) => c.slice(0, 2))).toEqual([
      ['a', outcome],
      ['b', 'deleted']
    ])
    expect(deletedPaths()).toEqual(['/v3/memories/a', '/v3/memories/b'])
  })

  it('never calls a delete confirmed or changed when its answer got lost', async () => {
    omiApiDelete.mockImplementation(async () => {
      serve()
      throw new Error('Network Error')
    })
    const run = deleteMemoriesPaced(picks('a'), () => {})
    await vi.runAllTimersAsync()
    expect(await run).toMatchObject({ deleted: 0, changed: 0, unclear: 1 })
    expect(omiApiDelete).toHaveBeenCalledTimes(1)
  })

  it('does not claim a memory that somebody else deleted after the lookup', async () => {
    omiApiDelete.mockRejectedValue(status(404))
    const onResult = vi.fn()
    await deleteMemoriesPaced(picks('a'), onResult)
    expect(onResult.mock.calls[0].slice(1)).toEqual([
      'changed',
      expect.objectContaining({ deleted: 0, changed: 1 }),
      undefined
    ])
  })

  it('calls it failed when the request never left, for example without a token', async () => {
    omiApiDelete.mockRejectedValue(Object.assign(new Error('no token'), { notSent: true }))
    const run = deleteMemoriesPaced(picks('a'), () => {})
    await vi.runAllTimersAsync()
    expect(await run).toMatchObject({ failed: 1, unclear: 0, firstError: 'no token' })
  })

  it.each([
    ['0', 3000],
    ['soon', 3000],
    ['7', 7000]
  ])('after a 429 with Retry-After %s it waits %i ms', async (header, ms) => {
    omiApiDelete
      .mockRejectedValueOnce({ response: { status: 429, headers: { 'retry-after': header } } })
      .mockResolvedValue({})
    const run = deleteMemoriesPaced(picks('a'), () => {})
    await vi.advanceTimersByTimeAsync(ms - 1)
    expect(omiApiDelete).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(omiApiDelete).toHaveBeenCalledTimes(2)
    await run
  })

  it('names the first reason, not the last', async () => {
    omiApiDelete.mockRejectedValueOnce(status(400)).mockRejectedValueOnce(status(403))
    const run = deleteMemoriesPaced(picks('a', 'b'), () => {})
    await vi.runAllTimersAsync()
    expect((await run).firstError).toBe('HTTP 400')
  })

  it('keeps the lost answer in the count when the run ends at the next lookup', async () => {
    omiApiDelete.mockImplementation(async () => {
      omiApiGet.mockReset().mockRejectedValue(new Error('offline'))
      throw new Error('Network Error')
    })
    const run = deleteMemoriesPaced(picks('a', 'b'), () => {})
    await vi.runAllTimersAsync()
    expect(await run).toEqual({
      deleted: 0,
      failed: 0,
      changed: 0,
      unclear: 1,
      firstError: 'Network Error'
    })
  })

  it('does not call a delete unclear that was held back before it was sent', async () => {
    let stop = false
    omiApiDelete.mockImplementation(async () => {
      stop = true
      throw Object.assign(new Error('Request owner changed'), { notSent: true })
    })
    const run = deleteMemoriesPaced(
      picks('a'),
      () => {},
      () => stop
    )
    await vi.runAllTimersAsync()
    expect(await run).toEqual({ deleted: 0, failed: 0, changed: 0, unclear: 0 })
  })

  it('does not count a memory as deleted that was gone before the first try', async () => {
    serve()
    const run = deleteMemoriesPaced(picks('a'), () => {})
    await vi.runAllTimersAsync()
    expect(await run).toMatchObject({ deleted: 0, changed: 1 })
    expect(omiApiDelete).not.toHaveBeenCalled()
  })

  it('gives up after 30 rate-limited tries and calls it failed', async () => {
    omiApiDelete.mockRejectedValue(status(429))
    const run = deleteMemoriesPaced(picks('a'), () => {})
    await vi.runAllTimersAsync()
    expect(await run).toMatchObject({ deleted: 0, failed: 1, firstError: 'HTTP 429' })
    expect(omiApiDelete).toHaveBeenCalledTimes(30)
  })

  it('looks nothing up for a run that has ended, and gives no reason for it', async () => {
    let stop = false
    omiApiGet.mockImplementation(async (_path, o: { __canSend: () => boolean }) => {
      expect(o.__canSend()).toBe(true)
      stop = true
      expect(o.__canSend()).toBe(false)
      throw new Error('Request owner changed')
    })
    const run = deleteMemoriesPaced(
      picks('a'),
      () => {},
      () => stop
    )
    await vi.runAllTimersAsync()
    expect((await run).firstError).toBeUndefined()
  })

  it('ends the run when a memory cannot be looked up', async () => {
    omiApiGet.mockReset().mockRejectedValue(new Error('offline'))
    const run = deleteMemoriesPaced(picks('a', 'b'), () => {})
    await vi.runAllTimersAsync()
    expect(await run).toEqual({
      deleted: 0,
      failed: 0,
      changed: 0,
      unclear: 0,
      firstError: 'offline'
    })
    expect(omiApiDelete).not.toHaveBeenCalled()
  })

  it('does not delete when Stop is pressed during the lookup', async () => {
    let stop = false
    omiApiGet.mockImplementation(async () => {
      stop = true
      return page(['a'])
    })
    const run = deleteMemoriesPaced(
      picks('a'),
      () => {},
      () => stop
    )
    await vi.runAllTimersAsync()
    expect(await run).toEqual({
      deleted: 0,
      failed: 0,
      changed: 0,
      unclear: 0,
      firstError: undefined
    })
    expect(omiApiDelete).not.toHaveBeenCalled()
  })

  it('has the API client neither repeat a delete nor send one after Stop', async () => {
    let stop = false
    await deleteMemoriesPaced(
      picks('a'),
      () => {},
      () => stop
    )
    const options = omiApiDelete.mock.calls[0][1] as {
      __noRetry: boolean
      __canSend: () => boolean
    }
    expect(options.__noRetry).toBe(true)
    expect(options.__canSend()).toBe(true)
    stop = true
    expect(options.__canSend()).toBe(false)
  })

  it('stops paging once the memory is found', async () => {
    omiApiGet.mockImplementation(fakeBackend(2500))
    await deleteMemoriesPaced(picks('m600'), () => {})
    expect(omiApiGet).toHaveBeenCalledTimes(2)
    expect(deletedPaths()).toEqual(['/v3/memories/m600'])
  })
})
