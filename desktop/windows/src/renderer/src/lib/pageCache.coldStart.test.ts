// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  conversationsCache,
  isCompletedUpload,
  notifyConversationRowChange,
  hydrateConversationsFromDisk,
  invalidateConversationsCache,
  publishConversationsCache,
  type ConversationRow
} from './pageCache'

import type { Conversation } from './omiApi.generated'

const LAST_UID_KEY = 'omi.lastSignedInUid'
const KEY_A = 'omi.cache.conversations.userA'

const row = (id: string, extra: Partial<ConversationRow> = {}): ConversationRow => ({
  id,
  title: id,
  subtitle: '',
  preview: '',
  source: 'cloud',
  sortAt: 1,
  ...extra
})

beforeEach(() => {
  localStorage.clear()
  // Resets the in-memory cache AND the one-shot hydration flag.
  invalidateConversationsCache()
})
afterEach(() => localStorage.clear())

describe('pageCache — cold-start cache-first', () => {
  it('publishConversationsCache mirrors the rows to the per-uid snapshot', () => {
    localStorage.setItem(LAST_UID_KEY, 'userA')
    publishConversationsCache([row('c1'), row('c2')])
    const persisted = JSON.parse(localStorage.getItem(KEY_A) as string) as ConversationRow[]
    expect(persisted.map((r) => r.id)).toEqual(['c1', 'c2'])
  })

  it('excludes transient pending placeholders from the snapshot', () => {
    localStorage.setItem(LAST_UID_KEY, 'userA')
    publishConversationsCache([row('c1'), row('p1', { pending: true })])
    const persisted = JSON.parse(localStorage.getItem(KEY_A) as string) as ConversationRow[]
    expect(persisted.map((r) => r.id)).toEqual(['c1'])
  })

  it('hydrateConversationsFromDisk seeds rows from the snapshot but leaves loaded=false', () => {
    localStorage.setItem(LAST_UID_KEY, 'userA')
    localStorage.setItem(KEY_A, JSON.stringify([row('c1'), row('c2')]))
    hydrateConversationsFromDisk()
    expect(conversationsCache.rows?.map((r) => r.id)).toEqual(['c1', 'c2'])
    // loaded stays false so the revalidating fetch still runs on mount.
    expect(conversationsCache.loaded).toBe(false)
  })

  it('does not leak the snapshot across accounts (per-uid scoping)', () => {
    localStorage.setItem(LAST_UID_KEY, 'userA')
    localStorage.setItem(KEY_A, JSON.stringify([row('a-secret')]))
    // Account switch: teardown resets the in-memory cache + hydration flag.
    invalidateConversationsCache()
    localStorage.setItem(LAST_UID_KEY, 'userB')
    hydrateConversationsFromDisk()
    expect(conversationsCache.rows).toBeNull()
  })
})

describe('cleanup upload confirmation', () => {
  const completed = {
    id: 'cloud',
    source: 'desktop',
    client_platform: 'windows',
    created_at: '2026-12-23T23:59:00Z',
    started_at: '2026-12-23T23:59:00Z',
    structured: { title: 'sample' },
    is_locked: false,
    status: 'completed',
    finished_at: '2026-12-24T00:00:00Z',
    external_data: { from_segments_client_session_id: 'local' },
    transcript_segments: [{ text: 'hi', start: 0, end: 1, is_user: true }]
  } as Conversation

  it('requires the same session and cloud id, and never trusts a disk snapshot', () => {
    localStorage.setItem(LAST_UID_KEY, 'userA')
    publishConversationsCache([row('cloud')], [completed])
    expect(isCompletedUpload('local', 'cloud', 'hi')).toBe(true)
    expect(isCompletedUpload('other', 'cloud', 'hi')).toBe(false)
    expect(isCompletedUpload('local', 'other', 'hi')).toBe(false)
    expect(isCompletedUpload('local', 'cloud', 'Microphone:\nhi')).toBe(true)
    expect(isCompletedUpload('local', 'cloud', 'hi extra words')).toBe(false)
    conversationsCache.error = '503'
    expect(isCompletedUpload('local', 'cloud', 'hi')).toBe(false)
    invalidateConversationsCache()
    hydrateConversationsFromDisk()
    publishConversationsCache([row('cloud')])
    expect(isCompletedUpload('local', 'cloud', 'hi')).toBe(false)
  })

  it('is withdrawn when the cloud conversation is deleted, not when it is renamed', () => {
    publishConversationsCache([row('cloud')], [completed])
    notifyConversationRowChange('cloud', { title: 'Renamed' })
    expect(isCompletedUpload('local', 'cloud', 'hi')).toBe(true)
    notifyConversationRowChange('cloud', null)
    expect(isCompletedUpload('local', 'cloud', 'hi')).toBe(false)
  })

  it.each([
    { status: 'processing' },
    { status: undefined },
    { is_locked: true },
    { deferred: true },
    { home_step: 'transcribing' },
    { transcription_wait: 'overdue' },
    { transcription_admission: 'processing' },
    { tile_state: 'writing' },
    { audio_pending: true },
    { audio_processing: true },
    { record_audio_partial: {} },
    { client_platform: 'ios' },
    { is_locked: undefined },
    { discarded: true },
    { processing_state: 'local_pending' },
    { processing_deferred: true },
    { recording: true },
    { transcript_segments: [] },
    { transcript_segments: undefined },
    { transcript_segments: [{ text: ' ' }] },
    { finished_at: null },
    { external_data: null },
    { source: 'phone' }
  ])('revokes a previous confirmation for %j', (change) => {
    publishConversationsCache([row('cloud')], [completed])
    publishConversationsCache([row('cloud')], [{ ...completed, ...change } as Conversation])
    expect(isCompletedUpload('local', 'cloud', 'hi')).toBe(false)
  })
})
