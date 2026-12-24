// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ get: vi.fn(), delete: vi.fn() }))
const session = vi.hoisted(() => ({ currentUser: { uid: 'owner' } }))
vi.mock('./firebase', () => ({ auth: session }))
vi.mock('./apiClient', () => ({ omiApi: api }))
vi.mock('./pageCache', () => ({ invalidateConversationsCache: vi.fn() }))
vi.mock('./preferences', () => ({ getPreferences: () => ({ retentionMode: 'live' }) }))
vi.mock('./analytics', () => ({ trackEvent: vi.fn() }))

import { resetMemoriesCache } from './memoriesCache'
import { runRetentionSweep } from './retentionSweep'
import { deleteCloudConversation } from './conversations/mutations'

const empty = {
  id: 'cloud',
  status: 'completed',
  is_locked: false,
  created_at: '2026-01-01T00:00:00Z',
  started_at: '2026-01-01T00:00:00Z',
  structured: {
    title: '',
    overview: '',
    gist: '',
    sections: [],
    action_items: [],
    events: [],
    insights: [],
    participants: []
  },
  photos: [],
  audio_files: [],
  finished_at: '2026-01-01T00:00:15Z',
  transcript_segments: []
}
const synced = {
  id: 'local',
  kind: 'recording',
  transcript: 'hi',
  startedAt: Date.parse(empty.started_at),
  endedAt: Date.parse(empty.finished_at),
  syncState: 'done',
  cloudId: 'cloud',
  segments: [{ text: 'hi' }]
}
const spoken = {
  ...empty,
  source: 'desktop',
  client_platform: 'windows',
  external_data: { from_segments_client_session_id: 'local' },
  transcript_segments: [{ text: 'hi' }]
}
const junk = {
  id: 'memory',
  content: 'Uses Warp',
  uid: 'owner',
  is_locked: false,
  edited: false,
  manually_added: false,
  created_at: empty.created_at,
  updated_at: empty.finished_at
}
const response = (data: unknown, headers: Record<string, string> = {}) => ({
  status: 200,
  data,
  headers
})
const localDelete = vi.fn()
const listLocals = vi.fn()
const getLocal = vi.fn()
const list = vi.fn()
const detail = vi.fn()
const memories = vi.fn()

beforeEach(() => {
  vi.resetAllMocks()
  session.currentUser = { uid: 'owner' }
  localStorage.setItem('omi.lastSignedInUid', 'owner')
  vi.useFakeTimers()
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  vi.spyOn(console, 'log').mockImplementation(() => {})
  vi.stubGlobal('omi', {
    listLocalConversations: listLocals,
    getLocalConversation: getLocal,
    deleteLocalConversation: localDelete
  })
  listLocals.mockResolvedValue([])
  getLocal.mockResolvedValue(synced)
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
  localStorage.clear()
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
  const canSend = () => true
  await deleteCloudConversation('cloud', canSend)
  expect(api.delete.mock.calls).toEqual([
    [
      '/v1/conversations/cloud?cascade=true',
      { headers: { 'X-Omi-Delete-Intent': 'manual' }, __canSend: canSend }
    ]
  ])
})

it('never sends an automatic conversation DELETE even when every visible field is empty', async () => {
  await run()
  expect(api.delete).not.toHaveBeenCalled()
  expect(localDelete).not.toHaveBeenCalled()
})

it('only prunes a local copy once when the same cloud conversation stays visible', async () => {
  list.mockResolvedValue(response([spoken]))
  detail.mockResolvedValue(response(spoken))
  listLocals.mockResolvedValueOnce([synced]).mockResolvedValue([])
  await run()
  await run()
  expect(localDelete.mock.calls).toEqual([['local']])
  expect(detail).toHaveBeenCalledOnce()
  expect(api.delete).not.toHaveBeenCalled()
})

it.each([
  { is_locked: true },
  { is_locked: undefined },
  { status: 'processing' },
  { finished_at: null },
  { finished_at: 'invalid' },
  { record_audio_partial: { reason: 'budget_limit' } },
  { capture_coverage: 'incomplete' },
  { capture_coverage: 'unknown' },
  { capture_coverage: 'future' },
  { home_step: 'transcribing' },
  { home_step: 'writing_notes' },
  { home_step: 'future' },
  { recording_pieces: {} },
  { recording: 0 },
  { summary_retryable: '' },
  { processing_state: '' },
  { transcription_wait: false },
  { transcript_segments: undefined },
  { processing_state: 'local_pending' },
  { transcription_admission: 'processing' },
  { transcript_segments: [{ text: 'You:' }] }
])('skips an unsafe list row %j', async (patch) => {
  list.mockResolvedValue(response([{ ...spoken, ...patch }]))
  listLocals.mockResolvedValue([synced])
  await run()
  expect(detail).not.toHaveBeenCalled()
  expect(api.delete).not.toHaveBeenCalled()
})

it.each([
  ...[
    { structured: undefined },
    { structured: {} },
    { created_at: undefined },
    { started_at: undefined },
    { summary_retryable: true },
    { summary_on_open: true },
    { id: 'other' },
    { status: 'processing' },
    { finished_at: null },
    { transcript_segments: null }
  ].map((patch) => response({ ...spoken, ...patch })),
  response(spoken, { 'x-omi-list-truncated': 'true' }),
  { ...response(spoken), status: 206 }
])('requires a matching complete cloud detail before removing a local copy %j', async (result) => {
  list.mockResolvedValue(response([spoken]))
  listLocals.mockResolvedValue([synced])
  detail.mockResolvedValue(result)
  await run()
  expect(detail).toHaveBeenCalledOnce()
  expect(localDelete).not.toHaveBeenCalled()
  expect(api.delete).not.toHaveBeenCalled()
})

it.each([
  null,
  response([]),
  response([empty], { 'X-Omi-List-Truncated': 'true' }),
  response([empty], { 'x-omi-has-more': 'true' }),
  response([empty], { 'X-Omi-Has-More': ' True ' }),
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
  response([{ id: 'M', content: 'Uses Warp' }]),
  ...[
    { uid: undefined },
    { uid: 'other' },
    { created_at: undefined },
    { updated_at: 'invalid' },
    { is_locked: undefined }
  ].map((patch) => response([{ ...junk, ...patch }])),
  response([junk], { 'x-omi-list-truncated': 'true' }),
  { ...response([junk]), status: 206 },
  response([{ ...junk, is_locked: true }]),
  response([junk, { id: 'malformed' }]),
  response([junk], { 'x-omi-has-more': 'true' })
])('does no cleanup on incomplete memory data %j', async (first) => {
  list.mockResolvedValue(response([spoken]))
  listLocals.mockResolvedValue([synced])
  detail.mockResolvedValue(response(spoken))
  memories.mockResolvedValueOnce(first)
  await run()
  expect(api.delete).not.toHaveBeenCalled()
  expect(localDelete).not.toHaveBeenCalled()
})

it.each(['cycle', 'truncated', 'failed'])(
  'cancels all cleanup after a %s cursor walk',
  async (reason) => {
    list.mockResolvedValue(response([spoken]))
    listLocals.mockResolvedValue([synced])
    detail.mockResolvedValue(response(spoken))
    memories
      .mockResolvedValueOnce(response([junk], { 'X-Omi-Memory-Next-Cursor': 'a' }))
      .mockResolvedValueOnce(response([], { 'X-Omi-Memory-Next-Cursor': 'b' }))
    if (reason === 'failed') memories.mockRejectedValueOnce(new Error('offline'))
    else if (reason === 'cycle')
      memories.mockResolvedValueOnce(response([], { 'X-Omi-Memory-Next-Cursor': 'a' }))
    else memories.mockResolvedValueOnce(response([], { 'X-Omi-List-Truncated': 'true' }))
    await run()
    expect(memories.mock.calls.map(([config]) => config.params)).toEqual([
      { limit: 500, offset: 0 },
      { limit: 500, cursor: 'a' },
      { limit: 500, cursor: 'b' }
    ])
    expect(api.delete).not.toHaveBeenCalled()
    expect(localDelete).not.toHaveBeenCalled()
  }
)

it('still removes junk after a complete memory walk', async () => {
  list.mockResolvedValue(response([spoken]))
  memories.mockResolvedValueOnce(response([junk]))
  await run()
  expect(api.delete.mock.calls.map(([path]) => path)).toEqual(['/v3/memories/memory'])
})

it('stops automatic conversation and memory deletes on account change', async () => {
  list.mockResolvedValue(response([spoken]))
  listLocals.mockResolvedValue([synced])
  memories.mockResolvedValueOnce(response([junk]))
  detail.mockImplementationOnce(() => {
    session.currentUser = { uid: 'other' }
    return response(empty)
  })
  await run()
  expect(api.delete).not.toHaveBeenCalled()
})

it('stops both cleanup paths if the cache resets after the memory list completes', async () => {
  list.mockResolvedValue(response([spoken]))
  listLocals.mockResolvedValue([synced])
  memories.mockResolvedValueOnce(response([junk]))
  detail.mockImplementationOnce(() => {
    resetMemoriesCache()
    return response(spoken)
  })
  await run()
  expect(detail).toHaveBeenCalledOnce()
  expect(localDelete).not.toHaveBeenCalled()
  expect(api.delete).not.toHaveBeenCalled()
})

it('does not retry after a cache reset during a 429 wait with the same owner', async () => {
  memories.mockResolvedValueOnce(response([junk]))
  api.delete.mockRejectedValueOnce({ response: { status: 429, headers: { 'retry-after': '1' } } })
  setTimeout(resetMemoriesCache, 100)
  await run()
  expect(api.delete).toHaveBeenCalledTimes(1)
  expect(api.delete.mock.calls[0][1].__canSend()).toBe(false)
})

it('skips a failed detail read', async () => {
  list.mockResolvedValue(response([spoken]))
  listLocals.mockResolvedValue([synced])
  detail.mockRejectedValueOnce(Error('503'))
  await run()
  expect(detail).toHaveBeenCalledOnce()
  expect(localDelete).not.toHaveBeenCalled()
  expect(api.delete).not.toHaveBeenCalled()
})

it('preserves a short local transcript if the linked finished peer contains different content', async () => {
  list.mockResolvedValue(response([spoken]))
  detail.mockResolvedValue(response(spoken))
  listLocals.mockResolvedValue([
    { ...synced, transcript: 'do not share' },
    { ...synced, id: 'other', segments: [{ text: 'not yet synced' }] }
  ])
  await run()
  expect(localDelete).not.toHaveBeenCalled()
})

it('does not start a live sweep while Firebase and the local account disagree', async () => {
  session.currentUser = { uid: 'other' }
  await run()
  expect(api.delete).not.toHaveBeenCalled()
})

it('fences automatic memory deletion when the Firebase session changes', async () => {
  memories.mockResolvedValueOnce(response([junk]))
  await run()
  expect(api.delete).toHaveBeenCalledTimes(1)
  for (const [, config] of api.delete.mock.calls) expect(config.__canSend()).toBe(true)
  session.currentUser = { uid: 'other' }
  for (const [, config] of api.delete.mock.calls) expect(config.__canSend()).toBe(false)
})

it.each([
  { external_data: { from_segments_client_session_id: 'another' } },
  { external_data: null },
  { source: 'phone' },
  { started_at: empty.finished_at },
  { is_locked: true },
  { home_step: 'transcribing' },
  { transcript_segments: [{ text: 'bye' }] }
])('requires a fresh, finished detail for the same local recording %j', async (patch) => {
  list.mockResolvedValue(response([spoken]))
  detail.mockResolvedValue(response({ ...spoken, ...patch }))
  listLocals.mockResolvedValue([synced])
  await run()
  expect(detail).toHaveBeenCalledOnce()
  expect(localDelete).not.toHaveBeenCalled()
})
it.each([
  { title: 'My own title' },
  { transcript: 'modified' },
  { syncState: 'pending' },
  { cloudId: 'new' }
])('preserves a local change before delete %j', async (patch) => {
  list.mockResolvedValue(response([spoken]))
  detail.mockResolvedValue(response(spoken))
  listLocals.mockResolvedValue([synced])
  getLocal.mockResolvedValue({ ...synced, ...patch })
  await run()
  expect(localDelete).not.toHaveBeenCalled()
})
it('rejects mismatched session or unsynced user title at selection', async () => {
  list.mockResolvedValue(response([spoken]))
  detail.mockResolvedValue(response(spoken))
  listLocals.mockResolvedValue([
    { ...synced, id: 'other' },
    { ...synced, title: 'My own title' }
  ])
  await run()
  expect(detail).not.toHaveBeenCalled()
  expect(localDelete).not.toHaveBeenCalled()
})
it('rechecks owner after the last local read', async () => {
  list.mockResolvedValue(response([spoken]))
  detail.mockResolvedValue(response(spoken))
  listLocals.mockResolvedValue([synced])
  getLocal.mockImplementation(() => {
    session.currentUser = { uid: 'other' }
    return synced
  })
  await run()
  expect(localDelete).not.toHaveBeenCalled()
})
it.each([' True ', 'TRUE', 'unknown'])(
  'blocks all deletes for ambiguous memory continuation %s on a later page',
  async (value) => {
    memories
      .mockResolvedValueOnce(response([junk], { 'X-Omi-Memory-Next-Cursor': 'next' }))
      .mockResolvedValueOnce(response([], { 'X-Omi-Has-More': value }))
    await run()
    expect(api.delete).not.toHaveBeenCalled()
    expect(localDelete).not.toHaveBeenCalled()
  }
)

it.each([
  { user_overview: 'Personal note' },
  { structured: { ...empty.structured, title: 'Saved title' } },
  { calendar_event: { id: 'event' } },
  { calendar_event_id: 'event' },
  { capture_group: { id: 'group' } },
  { call_id: 'call' },
  { folder_id: 'personal' },
  { starred: true },
  { title_locked: true }
])('keeps cloud rows with linked context or user curation %j', async (patch) => {
  list.mockResolvedValue(response([{ ...empty, ...patch }]))
  detail.mockResolvedValue(response({ ...empty, ...patch }))
  await run()
  expect(api.delete).not.toHaveBeenCalled()
})
it.each([
  { conversation_id: 'cloud', content: 'My saved detail' },
  { conversation_id: 'cloud', edited: true, content: 'My correction' },
  { conversation_id: 'cloud', edited: true, content: 'Uses Warp' },
  { conversation_id: 'cloud', edited: undefined, content: 'Uses Warp' },
  { conversation_id: 'cloud', manually_added: true, content: 'Uses Warp' }
])(
  'keeps a conversation with linked memory and protects manual memory changes %j',
  async (patch) => {
    memories.mockResolvedValueOnce(response([{ ...junk, ...patch }]))
    await run()
    expect(api.delete).not.toHaveBeenCalled()
  }
)

it.each(['chat', 'long'])('retains a fully synced %s row', async (kind) => {
  const transcript = kind === 'chat' ? 'hi' : 'a longer conversation with more words'
  const local = {
    ...synced,
    kind: kind === 'chat' ? 'chat' : 'recording',
    transcript,
    segments: [{ text: transcript }]
  }
  const peer = { ...spoken, transcript_segments: local.segments }
  list.mockResolvedValue(response([peer]))
  detail.mockResolvedValue(response(peer))
  listLocals.mockResolvedValue([local])
  getLocal.mockResolvedValue(local)
  await run()
  expect(localDelete).not.toHaveBeenCalled()
  expect(api.delete).not.toHaveBeenCalled()
})
