import { it, expect, vi } from 'vitest'
import {
  addPendingConversation,
  clearPendingConversations,
  getPendingConversations,
  reconcilePending,
  refreshCloudConversations,
  subscribeCloudRefresh,
  type ConversationRow
} from './pageCache'

it('gives pending conversations distinct ids created in the same millisecond', () => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-10-19T00:00:00Z'))

  const first = addPendingConversation('first', Date.now())
  const second = addPendingConversation('second', Date.now())
  const [firstKind, firstTimestamp, firstSequence] = first.split('-')
  const [secondKind, secondTimestamp, secondSequence] = second.split('-')

  expect(first).not.toBe(second)
  expect([firstKind, firstTimestamp]).toEqual([secondKind, secondTimestamp])
  expect(firstKind).toBe('pending')
  expect(firstSequence).not.toBe(secondSequence)

  clearPendingConversations()
  vi.useRealTimers()
})

it('drops the pending row of a long conversation when its server row arrives', () => {
  const now = Date.now()
  const cloud = (sortAt: number): ConversationRow => ({
    id: 'c',
    title: 'T',
    subtitle: '',
    preview: '',
    source: 'cloud',
    sortAt
  })
  // It ran for 20 minutes; the server dates its row when the conversation began.
  addPendingConversation('hello', now - 20 * 60_000)
  reconcilePending([cloud(now - 60 * 60_000)]) // an earlier conversation: no match
  expect(getPendingConversations()).toHaveLength(1)
  reconcilePending([cloud(now - 20 * 60_000)])
  expect(getPendingConversations()).toEqual([])
})

it('refreshCloudConversations coalesces rapid calls into one debounced notify', () => {
  vi.useFakeTimers()
  let calls = 0
  const unsub = subscribeCloudRefresh(() => {
    calls++
  })
  refreshCloudConversations()
  refreshCloudConversations()
  vi.advanceTimersByTime(500)
  expect(calls).toBe(1) // two rapid calls coalesced into one
  unsub()
  refreshCloudConversations()
  vi.advanceTimersByTime(500)
  expect(calls).toBe(1) // no notify after unsubscribe
  vi.useRealTimers()
})
