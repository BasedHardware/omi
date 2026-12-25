// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { LocalConversation, SyncSegment } from '../../../../shared/types'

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

import { LAST_UID_KEY } from '../authTeardown'
import * as gate from '../../../../main/ipc/uploadGate'
import {
  __resetRetryThrottle,
  resyncConversation,
  retryUnsyncedConversations,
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

beforeEach(() => {
  firebase.auth.currentUser = { uid: 'a' }
  recovery.enabled = true
  recovery.track.mockClear()
  __resetRetryThrottle()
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
  localStorage.setItem(LAST_UID_KEY, 'a')
  vi.stubGlobal('window', {
    omi: {
      getLocalConversation: vi.fn(async (id: string) => store.get(id) ?? null),
      updateLocalConversationSync: vi.fn(async (id: string, patch) => {
        const r = store.get(id)
        if (r) store.set(id, { ...r, ...patch, syncState: patch.syncState })
      }),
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

  it('stops a retry pass when the account changes, and leaves the rest as they were', async () => {
    const rows = [row({ id: 'local-1' }), row({ id: 'local-2' })]
    for (const r of rows) store.set(r.id, r)
    post.mockImplementation(async () => {
      firebase.auth.currentUser = { uid: 'b' }
      return { data: { id: 'cloud-new' } }
    })
    await retryUnsyncedConversations(rows, Date.now() + 120_000)
    expect(post).toHaveBeenCalledOnce()
    expect(store.get('local-1')?.syncState).toBe('done')
    expect(store.get('local-2')).toEqual(rows[1])
  })

  it('looks for an uploaded copy only in the list of the account that owns the row', async () => {
    const waiting = row({ syncState: 'unconfirmed' })
    store.set(waiting.id, waiting)
    await syncLocalConversation(waiting)
    const { __canSend } = listRecent.mock.calls[0][1]
    expect(__canSend()).toBe(true)
    firebase.auth.currentUser = { uid: 'b' }
    expect(__canSend()).toBe(false)
  })

  it('sends nothing while local data is still being switched to the account', async () => {
    const pending = row({})
    store.set(pending.id, pending)
    firebase.auth.currentUser = { uid: 'b' }
    expect(await syncLocalConversation(pending)).toBeNull()
    expect(store.get(pending.id)).toEqual(pending)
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
