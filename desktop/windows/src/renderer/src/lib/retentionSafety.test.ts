// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ get: vi.fn(), delete: vi.fn() }))
const session = vi.hoisted(() => ({ currentUser: {} }))
vi.mock('./firebase', () => ({ auth: session }))
vi.mock('./apiClient', () => ({ omiApi: api }))
vi.mock('./pageCache', () => ({ invalidateConversationsCache: vi.fn() }))
vi.mock('./preferences', () => ({ getPreferences: () => ({ retentionMode: 'live' }) }))
vi.mock('./analytics', () => ({ trackEvent: vi.fn() }))

import { runRetentionSweep } from './retentionSweep'
import { deleteCloudConversation } from './conversations/mutations'

const empty = {
  id: 'cloud',
  status: 'completed',
  is_locked: false,
  finished_at: '2026-01-01T00:00:15Z',
  transcript_segments: []
}
const synced = {
  id: 'local',
  kind: 'recording',
  transcript: 'hi',
  startedAt: 1000,
  endedAt: 2000,
  syncState: 'done',
  cloudId: 'cloud',
  segments: [{ text: 'hi' }]
}
const spoken = { ...empty, transcript_segments: [{ text: 'hi' }] }
const junk = { id: 'memory', content: 'Uses Warp' }
const response = (data: unknown, headers: Record<string, string> = {}) => ({
  status: 200,
  data,
  headers
})
const localDelete = vi.fn()
const listLocals = vi.fn()
const list = vi.fn()
const detail = vi.fn()
const memories = vi.fn()

beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers()
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  vi.spyOn(console, 'log').mockImplementation(() => {})
  vi.stubGlobal('omi', { listLocalConversations: listLocals, deleteLocalConversation: localDelete })
  listLocals.mockResolvedValue([])
  list.mockResolvedValue(response([empty]))
  detail.mockResolvedValue(response(empty))
  memories.mockResolvedValue(response([]))
  api.get.mockImplementation((path: string, opts) => {
    if (path === '/v3/memories') return memories(opts)
    if (path === '/v1/conversations') return list()
    if (path === '/v1/conversations/cloud') return detail()
    throw Error('unexpected request')
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function run(): Promise<void> {
  const pending = runRetentionSweep('scheduled')
  await vi.runAllTimersAsync()
  await pending
}

it('only the direct user action carries manual delete intent', async () => {
  await deleteCloudConversation('cloud')
  expect(api.delete.mock.calls).toEqual([
    ['/v1/conversations/cloud?cascade=true', { headers: { 'X-Omi-Delete-Intent': 'manual' } }]
  ])
})

it('checks a finished empty detail without enriching it, then deletes without manual intent', async () => {
  await run()
  expect(api.get).toHaveBeenCalledWith('/v1/conversations/cloud', { params: { status_poll: 1 } })
  expect(api.delete.mock.calls).toEqual([
    ['/v1/conversations/cloud?cascade=true', expect.objectContaining({ __noRetry: true })]
  ])
  expect(api.delete.mock.calls[0][1].headers).toBeUndefined()
})

it.each([
  { is_locked: true },
  { is_locked: undefined },
  { status: 'processing' },
  { finished_at: null },
  { finished_at: 'invalid' },
  { record_audio_partial: { reason: 'budget_limit' } },
  { capture_coverage: 'incomplete' },
  { transcript_segments: undefined },
  { processing_state: 'local_pending' },
  { transcription_admission: 'processing' },
  { transcript_segments: [{ text: 'You:' }] }
])('skips an unsafe list row %j', async (patch) => {
  list.mockResolvedValue(response([{ ...empty, ...patch }]))
  await run()
  expect(detail).not.toHaveBeenCalled()
  expect(api.delete).not.toHaveBeenCalled()
})

it.each([
  response(spoken),
  response({ ...empty, is_locked: true }),
  response({ ...empty, id: 'other' }),
  response({ ...empty, status: 'processing' }),
  response({ ...empty, finished_at: null }),
  response({ ...empty, transcript_segments: null }),
  response(empty, { 'x-omi-list-truncated': 'true' }),
  { ...response(empty), status: 206 }
])('requires a complete matching empty detail %j', async (result) => {
  detail.mockResolvedValue(result)
  await run()
  expect(api.delete).not.toHaveBeenCalled()
})

it.each([
  null,
  response([]),
  response([empty], { 'X-Omi-List-Truncated': 'true' }),
  response([empty], { 'x-omi-has-more': 'true' }),
  { ...response([empty]), status: 206 }
])('does no cleanup after a failed or incomplete conversation read %j', async (result) => {
  if (result) list.mockResolvedValue(result)
  else list.mockRejectedValue(Error('503'))
  listLocals.mockResolvedValue([synced])
  memories.mockResolvedValueOnce(response([junk]))
  await run()
  expect(api.delete).not.toHaveBeenCalled()
  expect(localDelete).not.toHaveBeenCalled()
})

it('only removes short local recordings with a finished, synced cloud copy', async () => {
  list.mockResolvedValue(response([spoken]))
  detail.mockResolvedValue(response(spoken))
  listLocals.mockResolvedValue([
    synced,
    ...['local_only', 'pending', 'posting', 'failed', 'unconfirmed'].map((syncState) => ({
      ...synced,
      id: syncState,
      syncState
    })),
    { ...synced, id: 'missing', cloudId: 'absent' },
    { ...synced, id: 'chat', kind: 'chat' },
    { ...synced, id: 'unfinished', endedAt: 0 }
  ])
  await run()
  expect(localDelete.mock.calls).toEqual([['local']])
  expect(api.delete).not.toHaveBeenCalled()
})

it.each([
  response([junk], { 'x-omi-list-truncated': 'true' }),
  { ...response([junk]), status: 206 },
  response([{ ...junk, is_locked: true }]),
  response([junk, { id: 'malformed' }]),
  response([junk], { 'x-omi-has-more': 'true' })
])('does no cleanup on incomplete memory data %j', async (first) => {
  memories.mockResolvedValueOnce(first)
  await run()
  expect(api.delete).not.toHaveBeenCalled()
  expect(localDelete).not.toHaveBeenCalled()
})

it('still removes junk after a complete memory walk', async () => {
  list.mockResolvedValue(response([spoken]))
  memories.mockResolvedValueOnce(response([junk]))
  await run()
  expect(api.delete.mock.calls.map(([path]) => path)).toEqual(['/v3/memories/memory'])
})

it('stops automatic conversation and memory deletes on account change', async () => {
  memories.mockResolvedValueOnce(response([junk]))
  detail.mockImplementationOnce(() => {
    session.currentUser = {}
    return response(empty)
  })
  await run()
  expect(api.delete).not.toHaveBeenCalled()
})

it('skips a failed detail read', async () => {
  detail.mockRejectedValueOnce(Error('503'))
  await run()
  expect(api.delete).not.toHaveBeenCalled()
})
