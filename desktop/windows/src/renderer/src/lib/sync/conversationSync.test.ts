// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ConversationSyncPatch, LocalConversation, SyncSegment } from '../../../../shared/types'

// axios + firebase are pulled in transitively; stub the network client so nothing
// leaves the process. We drive behavior through the window.omi fake + claim/post.
const post = vi.fn()
const listRecent = vi.fn().mockResolvedValue({ data: [] })
vi.mock('../apiClient', () => ({
  omiApi: {
    post: (...a: unknown[]) => post(...a),
    get: (...a: unknown[]) => listRecent(...a)
  }
}))
const firebase = vi.hoisted(() => ({ auth: { currentUser: { uid: 'a' } as { uid: string } | null } }))
vi.mock('../firebase', () => firebase)
vi.mock('../preferences', () => ({ getPreferences: () => ({ language: 'en' }) }))

const recovery = vi.hoisted(() => ({ enabled: true, track: vi.fn() }))
vi.mock('../recordingRecovery', () => ({
  recordingRecoveryEnabled: () => recovery.enabled,
  trackRecordingRecovery: recovery.track
}))

import * as gate from '../../../../main/ipc/uploadGate'
import {
  MAX_SLOW_SYNC_ATTEMPTS,
  __resetRetryThrottle,
  resyncConversation,
  retryUnsyncedConversations,
  syncBadgeFor,
  syncLocalConversation
} from './conversationSync'

const SEGS: SyncSegment[] = [
  { text: 'hi', speaker: 'SPEAKER_0', speaker_id: 0, is_user: true, person_id: null, start: 0, end: 1 }
]

function row(over: Partial<LocalConversation>): LocalConversation {
  return {
    id: 'local-1',
    startedAt: Date.UTC(2026, 6, 10, 12, 0, 0),
    endedAt: Date.UTC(2026, 6, 10, 12, 5, 0),
    transcript: 'You: hi',
    createdAt: Date.UTC(2026, 6, 10, 12, 5, 0),
    syncState: 'pending',
    segments: SEGS,
    ...over
  }
}

let store: Map<string, LocalConversation>
let claim: ReturnType<typeof vi.fn>
// What the main process does (conversationOutbox.ts, tested there against SQLite).
const read = (id: string): LocalConversation | null => {
  const r = store.get(id)
  if (r?.syncState === 'posting' && !gate.isBeingSent(id)) {
    store.set(id, { ...r, syncState: 'unconfirmed' })
  }
  return store.get(id) ?? null
}
const update = (id: string, patch: ConversationSyncPatch): void => {
  const r = store.get(id)
  if (!r || (patch.onlyFrom && r.syncState !== patch.onlyFrom)) return
  const { attempts, onlyFrom: _onlyFrom, ...fields } = patch
  const tried = r.syncAttempts ?? 0
  const syncAttempts = attempts === 'restart' ? 1 : attempts === 'add' ? tried + 1 : tried
  store.set(id, { ...r, ...fields, syncAttempts })
}

beforeEach(() => {
  firebase.auth.currentUser = { uid: 'a' }
  recovery.enabled = true
  recovery.track.mockClear()
  __resetRetryThrottle()
  localStorage.clear()
  post.mockReset().mockResolvedValue({ data: { id: 'cloud-new' } })
  listRecent.mockReset().mockResolvedValue({ data: [] })
  store = new Map()
  // Default claim: real CAS semantics against the in-memory store.
  claim = vi.fn(async (id: string, reset?: boolean) => {
    const r = store.get(id)
    if (!r || !['pending', 'failed', 'unconfirmed'].includes(r.syncState ?? 'local_only')) return false
    store.set(id, { ...r, syncState: 'posting', syncAttempts: reset ? 1 : (r.syncAttempts ?? 0) + 1 })
    return true
  })
  vi.stubGlobal('window', {
    omi: {
      getLocalConversation: vi.fn(async (id: string) => read(id)),
      updateLocalConversationSync: vi.fn(async (id: string, patch) => update(id, patch)),
      claimConversationForPosting: claim,
      beginUpload: async () => gate.beginUpload(),
      mayUpload: async (ticket: number | null) => gate.mayUpload(ticket),
      endUpload: async () => gate.endUpload()
    }
  })
})

afterEach(() => vi.unstubAllGlobals())

describe('syncLocalConversation — stale-snapshot safety (C1)', () => {
  it('re-reads fresh state: a caller holding a stale pending snapshot bails when the row is already done', async () => {
    // DB truth: already synced. Caller passes a STALE 'pending' snapshot.
    store.set('local-1', row({ syncState: 'done', cloudId: 'cloud-existing' }))
    const out = await syncLocalConversation(row({ syncState: 'pending' }))
    expect(out).toEqual({ status: 'done', cloudId: 'cloud-existing', deduped: false })
    expect(post).not.toHaveBeenCalled() // no duplicate POST
    expect(claim).not.toHaveBeenCalled() // never even claimed
    expect(store.get('local-1')!.syncState).toBe('done') // not clobbered
  })

  it('losing the CAS claim (another driver owns it) yields skipped, no POST', async () => {
    store.set('local-1', row({ syncState: 'pending' }))
    claim.mockResolvedValueOnce(false)
    const out = await syncLocalConversation(row({ syncState: 'pending' }))
    expect(out).toEqual({ status: 'skipped' })
    expect(post).not.toHaveBeenCalled()
  })

  it('happy path: fresh pending → claim wins → POST → done', async () => {
    store.set('local-1', row({ syncState: 'pending' }))
    const out = await syncLocalConversation(row({ syncState: 'pending' }))
    expect(out).toMatchObject({ status: 'done', cloudId: 'cloud-new' })
    expect(claim).toHaveBeenCalledWith('local-1', false)
    expect(post).toHaveBeenCalledOnce()
  })

  it('retries the original session when another desktop posted at the same time', async () => {
    const original = row({ syncState: 'unconfirmed' })
    store.set(original.id, original)
    listRecent.mockResolvedValueOnce({
      data: [
        {
          id: 'other',
          source: 'desktop',
          external_data: { from_segments_client_session_id: 'other-session' },
          started_at: new Date(original.startedAt).toISOString(),
          finished_at: new Date(original.endedAt).toISOString()
        }
      ]
    })
    expect(await syncLocalConversation(original)).toMatchObject({
      status: 'done',
      cloudId: 'cloud-new'
    })
    expect(post).toHaveBeenCalledOnce()
    expect(post.mock.calls[0][1]).toMatchObject({ client_session_id: original.id })
  })

  it('leaves an ambiguous upload alone on a malformed cloud list', async () => {
    const original = row({ syncState: 'unconfirmed' })
    store.set(original.id, original)
    listRecent.mockResolvedValueOnce({ data: {} })
    expect(await syncLocalConversation(original)).toMatchObject({ status: 'unconfirmed' })
    expect(claim).not.toHaveBeenCalled()
    expect(post).not.toHaveBeenCalled()
  })

  it('a crash-orphaned posting row is recovered to unconfirmed (dedupe runs before any re-post)', async () => {
    store.set('local-1', row({ syncState: 'posting' }))
    listRecent.mockResolvedValueOnce({
      data: [{ id: 'cloud-twin', started_at: '2026-07-10T12:00:00.000Z', finished_at: '2026-07-10T12:05:00.000Z' }]
    })
    const out = await syncLocalConversation(row({ syncState: 'posting' }))
    expect(out).toMatchObject({ status: 'done', cloudId: 'cloud-twin', deduped: true })
    expect(post).not.toHaveBeenCalled() // adopted the twin, did not duplicate
  })
})

describe('resyncConversation — manual recovery of a wedged row (M2)', () => {
  it('re-drives a failed row, resetting the attempt cap via claim(reset=true)', async () => {
    store.set('local-1', row({ syncState: 'failed', syncAttempts: 10 }))
    const out = await resyncConversation('local-1')
    expect(out).toMatchObject({ status: 'done', cloudId: 'cloud-new' })
    expect(claim).toHaveBeenCalledWith('local-1', true) // attempts reset
    expect(post).toHaveBeenCalledOnce()
  })

  it('refuses a segmentless or missing row', async () => {
    store.set('local-1', row({ syncState: 'failed', segments: [] }))
    expect(await resyncConversation('local-1')).toBeNull()
    expect(await resyncConversation('nope')).toBeNull()
    expect(post).not.toHaveBeenCalled()
  })
})

describe('recordings over the server segment limit', () => {
  const LONG: SyncSegment[] = Array.from({ length: 502 }, (_, i) => ({ ...SEGS[0], text: `t${i}` }))
  const postedSegments = (): SyncSegment[] => post.mock.calls[0][1].transcript_segments
  const http = (status: number): unknown => ({ isAxiosError: true, response: { status } })
  const stuck = (over: Partial<LocalConversation> = {}): LocalConversation =>
    row({ segments: LONG, syncState: 'failed', syncAttempts: 10, syncError: 'HTTP 422', ...over })

  it('uploads at most 500 segments, keeps the stored row whole, and reports it', async () => {
    store.set('local-1', row({ segments: LONG }))
    expect(await syncLocalConversation(row({}))).toMatchObject({ status: 'done' })
    expect(postedSegments()).toHaveLength(500)
    expect(postedSegments().map((s) => s.text).join(' ')).toBe(LONG.map((s) => s.text).join(' '))
    expect(store.get('local-1')!.segments).toHaveLength(502)
    expect(recovery.track.mock.calls[0][0]).toMatchObject({
      reason: 'segment_limit',
      outcome: 'recovered'
    })
  })

  it('switch off: sends every segment, and an exhausted row stays exhausted', async () => {
    recovery.enabled = false
    store.set('local-1', row({ segments: LONG }))
    await syncLocalConversation(row({}))
    expect(postedSegments()).toHaveLength(502)
    expect(recovery.track).not.toHaveBeenCalled()
    store.set('local-1', stuck())
    expect(await retryUnsyncedConversations([stuck()])).toBe(false)
    expect(post).toHaveBeenCalledOnce()
  })

  it('retries a row that ran out of attempts on size alone', async () => {
    store.set('local-1', stuck())
    expect(await retryUnsyncedConversations([stuck()])).toBe(true)
    expect(claim).toHaveBeenCalledWith('local-1', true)
    expect(postedSegments()).toHaveLength(500)
  })

  it('gives fresh attempts only once, and only for a size refusal', async () => {
    post.mockRejectedValue(http(422))
    store.set('local-1', stuck())
    await retryUnsyncedConversations([stuck()])
    const after = store.get('local-1')!
    expect(after).toMatchObject({ syncState: 'failed', syncError: 'compacted: HTTP 422' })
    for (const c of [
      { ...after, syncAttempts: 10 },
      stuck({ syncError: 'HTTP 500' }),
      stuck({ segments: SEGS })
    ]) {
      __resetRetryThrottle()
      await retryUnsyncedConversations([c])
    }
    expect(post).toHaveBeenCalledOnce()
  })
})

describe('a retry pass over a backlog', () => {
  const MINUTE = 60_000
  const DAY = 24 * 60 * MINUTE
  const answer = (status?: number, headers = {}): object => ({
    isAxiosError: true,
    message: 'timeout of 12000ms exceeded',
    ...(status && { response: { status, headers } })
  })
  const backlog = (n: number, over: Partial<LocalConversation> = {}): LocalConversation[] =>
    Array.from({ length: n }, (_, i) => {
      const r = row({ id: `row-${i}`, syncState: 'pending', ...over })
      store.set(r.id, r)
      return r
    })
  const rows = (): LocalConversation[] => [...store.keys()].map((id) => read(id)!)
  const postedIds = (): string[] => post.mock.calls.map((c) => c[1].client_session_id)

  it.each([429, 502, 503, 504, undefined])('ends at the first outage (%s)', async (status) => {
    post.mockRejectedValue(answer(status))
    await retryUnsyncedConversations(backlog(5))
    expect(post).toHaveBeenCalledTimes(1)
    expect(post.mock.calls[0][2]).toMatchObject({ __maxRetries: 0 })
  })

  it('ends when the cloud list cannot be read, and asks for it once', async () => {
    listRecent.mockRejectedValue(answer(503))
    await retryUnsyncedConversations(backlog(3, { syncState: 'unconfirmed' }))
    expect(listRecent).toHaveBeenCalledTimes(1)
    expect(listRecent.mock.calls[0][1]).toMatchObject({ __maxRetries: 0 })
    expect(post).not.toHaveBeenCalled()
  })

  it('goes on past a row the server refuses for its content', async () => {
    post.mockRejectedValueOnce(answer(422)).mockRejectedValueOnce(answer(500))
    await retryUnsyncedConversations(backlog(4))
    expect(postedIds()).toEqual(['row-0', 'row-1', 'row-2', 'row-3'])
  })

  it('waits as long as the server asked before the next pass', async () => {
    const start = Date.now()
    post.mockRejectedValueOnce(answer(429, { 'retry-after': '600' }))
    await retryUnsyncedConversations(backlog(2), start)
    await retryUnsyncedConversations(rows(), start + 9 * MINUTE)
    expect(post).toHaveBeenCalledTimes(1)
    await retryUnsyncedConversations(rows(), start + 11 * MINUTE)
    expect(post).toHaveBeenCalledTimes(3)
  })

  it('does not let one row that always times out hold back the others', async () => {
    post.mockImplementation(async (_path, req) => {
      if (req.client_session_id === 'row-0') throw answer(504)
      return { data: { id: `cloud-${req.client_session_id}` } }
    })
    const start = Date.now()
    await retryUnsyncedConversations(backlog(3), start)
    await retryUnsyncedConversations(rows(), start + MINUTE)
    expect(postedIds()).toEqual(['row-0', 'row-1', 'row-2', 'row-0'])
    expect(rows().map((r) => r.syncState)).toEqual(['failed', 'done', 'done'])
  })

  it('does not start a second pass while one is running', async () => {
    let release = (): void => {}
    post.mockImplementationOnce(
      () => new Promise((resolve) => (release = () => resolve({ data: { id: 'cloud-0' } })))
    )
    const all = backlog(2)
    const start = Date.now()
    const first = retryUnsyncedConversations(all, start)
    await vi.waitFor(() => expect(post).toHaveBeenCalledTimes(1))
    expect(await retryUnsyncedConversations(all, start + 2 * MINUTE)).toBe(false)
    expect(post).toHaveBeenCalledTimes(1)
    release()
    expect(await first).toBe(true)
    expect(post).toHaveBeenCalledTimes(2)
  })

  /** One pass after a restart, which forgets everything that is not stored. */
  const passAfterRestart = (now: number): Promise<boolean> => {
    __resetRetryThrottle()
    return retryUnsyncedConversations(rows(), now)
  }

  it.each([
    ['failed', 'HTTP 503', 503],
    ['unconfirmed', 'timeout of 12000ms exceeded', undefined]
  ] as const)('tries a given-up %s row once a day, also across restarts', async (...given) => {
    const [syncState, syncError, status] = given
    backlog(1, { syncState, syncAttempts: 10, syncError })
    post.mockRejectedValue(answer(status))
    const start = Date.now()
    for (const at of [0, DAY / 24, DAY / 2, DAY]) await passAfterRestart(start + at)
    expect(post).toHaveBeenCalledTimes(2)
    post.mockResolvedValue({ data: { id: 'cloud-new' } })
    expect(await passAfterRestart(start + 2 * DAY)).toBe(true)
  })

  it('looks for a given-up upload on the server before it sends it again', async () => {
    backlog(1, { syncState: 'posting', syncAttempts: 10 }) // the app closed on the tenth try
    listRecent.mockResolvedValue({
      data: [
        { id: 'cloud-0', source: 'desktop', external_data: { from_segments_client_session_id: 'row-0' } }
      ]
    })
    expect(await retryUnsyncedConversations(rows())).toBe(true)
    expect(rows()[0]).toMatchObject({ syncState: 'done', cloudId: 'cloud-0' })
    expect(post).not.toHaveBeenCalled()
  })

  it('stops for good after a limit, and then leaves it to the person', async () => {
    backlog(1, { syncState: 'unconfirmed', syncAttempts: MAX_SLOW_SYNC_ATTEMPTS - 1 })
    post.mockRejectedValue(answer())
    const start = Date.now()
    expect(syncBadgeFor(rows()[0])).toBe('pending')
    for (const day of [0, 1, 2]) await passAfterRestart(start + day * DAY)
    expect(post).toHaveBeenCalledTimes(1)
    expect(syncBadgeFor(rows()[0])).toBe('failed')
  })

  it('offers Retry, and sends nothing, when the app closed during the last try', async () => {
    backlog(1, { syncState: 'posting', syncAttempts: MAX_SLOW_SYNC_ATTEMPTS })
    await passAfterRestart(Date.now())
    expect(listRecent).not.toHaveBeenCalled()
    expect(post).not.toHaveBeenCalled()
    expect(syncBadgeFor(rows()[0])).toBe('failed')
  })

  it('leaves a row alone that another window is sending', async () => {
    backlog(1, { syncState: 'posting', syncAttempts: MAX_SLOW_SYNC_ATTEMPTS })
    gate.markBeingSent('row-0', 2)
    await passAfterRestart(Date.now())
    expect(await resyncConversation('row-0')).toBeNull()
    expect(syncBadgeFor(rows()[0])).toBe('pending')
    gate.stoppedSending('row-0', 2)
    expect(syncBadgeFor(rows()[0])).toBe('failed')
    expect(post).not.toHaveBeenCalled()
  })

  it.each([503, 500, undefined])(
    'offers Retry after the same limit when the check in the cloud keeps failing (%s)',
    async (status) => {
      backlog(1, { syncState: 'unconfirmed', syncAttempts: 1 })
      listRecent.mockRejectedValue(answer(status))
      const start = Date.now()
      // The quick tries, then one a day.
      for (let i = 0; i < 9; i++) await passAfterRestart(start + i * MINUTE)
      for (let day = 1; day < 30; day++) await passAfterRestart(start + day * DAY)
      expect(syncBadgeFor(rows()[0])).toBe('pending')
      for (let day = 30; day < 50; day++) await passAfterRestart(start + day * DAY)
      expect(syncBadgeFor(rows()[0])).toBe('failed')
      expect(listRecent).toHaveBeenCalledTimes(MAX_SLOW_SYNC_ATTEMPTS - 1)

      // Retry starts the count again, even when its own check fails.
      expect(await resyncConversation('row-0')).toMatchObject({ status: 'unconfirmed' })
      expect(rows()[0].syncAttempts).toBe(1)
      expect(syncBadgeFor(rows()[0])).toBe('pending')
      expect(post).not.toHaveBeenCalled()
    }
  )

  it('does not reopen a row that was found in the cloud while its check failed', async () => {
    backlog(1, { syncState: 'unconfirmed', syncAttempts: 1 })
    listRecent.mockImplementationOnce(async () => {
      update('row-0', { syncState: 'done', cloudId: 'cloud-0' }) // the list page found it
      throw answer(503)
    })
    await retryUnsyncedConversations(rows())
    expect(rows()[0]).toMatchObject({ syncState: 'done', cloudId: 'cloud-0', syncAttempts: 1 })
  })

  it('does not wait for a date far ahead after the clock was set back', async () => {
    backlog(1, { syncState: 'failed', syncAttempts: 10, syncError: 'HTTP 503' })
    post.mockRejectedValue(answer(503))
    const start = Date.now()
    await passAfterRestart(start + 400 * DAY)
    await passAfterRestart(start)
    expect(post).toHaveBeenCalledTimes(2)
  })

  it('leaves a row alone that gave up for a reason of its own', async () => {
    backlog(1, { syncState: 'failed', syncAttempts: 10, syncError: 'HTTP 500' })
    await retryUnsyncedConversations(rows())
    expect(post).not.toHaveBeenCalled()
  })
})

describe('uploads and the account', () => {
  it('fences every retry to the account that owns the recording', async () => {
    const pending = row({})
    store.set(pending.id, pending)
    await syncLocalConversation(pending)
    const { __canSend } = post.mock.calls[0][2]
    expect(await __canSend()).toBe(true)
    firebase.auth.currentUser = { uid: 'b' }
    expect(await __canSend()).toBe(false)
    firebase.auth.currentUser = null
    expect(await __canSend()).toBe(false)
  })

  it.each([syncLocalConversation, (c: LocalConversation) => resyncConversation(c.id)])(
    'sends a row for the account that asked, also when the next one signs in during the read',
    async (send) => {
      const pending = row({ syncState: 'unconfirmed' })
      store.set(pending.id, pending)
      const sending = send(pending)
      firebase.auth.currentUser = { uid: 'b' }
      await sending
      const requests = [
        ...listRecent.mock.calls.map((c) => c[1]),
        ...post.mock.calls.map((c) => c[2])
      ]
      expect(requests.length).toBeGreaterThan(0)
      for (const { __canSend } of requests) expect(await __canSend()).toBe(false)
    }
  )

  it('ends a retry pass with its session', async () => {
    const two = ['one', 'two'].map((id) => row({ id }))
    two.forEach((c) => store.set(c.id, c))
    post.mockImplementationOnce(async () => {
      firebase.auth.currentUser = { uid: 'b' }
      return { data: { id: 'cloud-one' } }
    })
    await retryUnsyncedConversations(two)
    expect(post).toHaveBeenCalledOnce()
    expect(store.get('two')).toEqual(two[1])
  })

  it('sends nothing while sign-out has paused uploads, then uploads the untouched row', async () => {
    const pending = row({})
    store.set(pending.id, pending)
    await gate.pauseUploads()
    expect((await syncLocalConversation(pending))?.status).toBe('skipped')
    expect((await resyncConversation(pending.id))?.status).toBe('skipped')
    expect(post).not.toHaveBeenCalled()
    expect(store.get(pending.id)).toEqual(pending)
    gate.resumeUploads()
    expect((await syncLocalConversation(pending))?.status).toBe('done')
  })

  it('never retries an upload that was waiting when sign-out paused', async () => {
    const pending = row({})
    store.set(pending.id, pending)
    let fail!: (e: unknown) => void
    post.mockImplementationOnce(() => new Promise((_resolve, reject) => (fail = reject)))
    const upload = syncLocalConversation(pending)
    await vi.waitFor(() => expect(post).toHaveBeenCalledOnce())
    const { __canSend } = post.mock.calls[0][2]
    const paused = gate.pauseUploads()
    expect(await __canSend()).toBe(false)
    fail(new Error('Request owner changed'))
    expect((await upload)?.status).toBe('unconfirmed')
    await paused
    gate.resumeUploads()
    expect(await __canSend()).toBe(false)
  })
})

describe('Retry sync ownership', () => {
  it.each(['manual', 'automatic'] as const)('keeps one POST when %s starts the read first', async (first) => {
    const failed = row({ syncState: 'failed', syncAttempts: 3 })
    store.set(failed.id, failed)
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    vi.mocked(window.omi.getLocalConversation).mockImplementationOnce(async () => {
      await gate
      return failed
    })
    const manual = () => resyncConversation(failed.id)
    const automatic = () => syncLocalConversation(failed)
    const pending = first === 'manual' ? manual() : automatic()
    const concurrent = await (first === 'manual' ? automatic() : manual())
    release()
    const outcome = await pending
    expect(post).toHaveBeenCalledOnce()
    expect(concurrent).toBeNull()
    expect(outcome).toMatchObject({ status: 'done', cloudId: 'cloud-new' })
    expect(store.get(failed.id)?.syncAttempts).toBe(first === 'manual' ? 1 : 4)
  })

  it('recovers an orphaned manual attempt before claiming a retry', async () => {
    store.set('local-1', row({ syncState: 'posting', syncAttempts: 10 }))
    expect(await resyncConversation('local-1')).toMatchObject({ status: 'done', cloudId: 'cloud-new' })
    expect(listRecent).toHaveBeenCalledOnce()
    expect(claim).toHaveBeenCalledWith('local-1', true)
    expect(post).toHaveBeenCalledOnce()
  })

  it('does not re-open a completed row or write a stale state before claiming', async () => {
    store.set('local-1', row({ syncState: 'done', cloudId: 'cloud-existing' }))
    expect(await resyncConversation('local-1')).toMatchObject({ status: 'done', cloudId: 'cloud-existing' })
    expect(window.omi.updateLocalConversationSync).not.toHaveBeenCalled()
    expect(post).not.toHaveBeenCalled()
  })
})

describe('Retry sync interruptions', () => {
  it('releases ownership after a rejected IPC read and suppresses a second manual retry', async () => {
    store.set('local-1', row({ syncState: 'failed' }))
    vi.mocked(window.omi.getLocalConversation).mockRejectedValueOnce(new Error('IPC unavailable'))
    await expect(resyncConversation('local-1')).rejects.toThrow('IPC unavailable')
    const first = resyncConversation('local-1')
    expect(await resyncConversation('local-1')).toBeNull()
    expect(await first).toMatchObject({ status: 'done' })
    expect(post).toHaveBeenCalledOnce()
  })

  it('keeps the row unconfirmed while the cloud lookup is unavailable', async () => {
    store.set('local-1', row({ syncState: 'posting' }))
    listRecent.mockRejectedValueOnce(new Error('offline'))
    expect(await resyncConversation('local-1')).toMatchObject({ status: 'unconfirmed' })
    expect(store.get('local-1')?.syncState).toBe('unconfirmed')
    expect(claim).not.toHaveBeenCalled()
    expect(post).not.toHaveBeenCalled()
  })

  it('does not use the stale snapshot after a row was removed', async () => {
    expect(await syncLocalConversation(row({ syncState: 'posting' }))).toBeNull()
    expect(listRecent).not.toHaveBeenCalled()
    expect(window.omi.updateLocalConversationSync).not.toHaveBeenCalled()
    expect(post).not.toHaveBeenCalled()
  })
})
