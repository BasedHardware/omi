import { describe, it, expect } from 'vitest'
import { isLocalConversationId, isPendingConversationId } from './conversationId'

describe('conversation id classification', () => {
  it('classifies local recording and chat ids as local', () => {
    expect(isLocalConversationId('local-abc123')).toBe(true)
    expect(isLocalConversationId('chat-abc123')).toBe(true)
    expect(isLocalConversationId('pending-1-x')).toBe(false)
    expect(isLocalConversationId('srv_realid')).toBe(false)
  })

  it('classifies optimistic placeholder ids as pending', () => {
    expect(isPendingConversationId('pending-1700000000000-abc')).toBe(true)
    expect(isPendingConversationId('local-abc')).toBe(false)
    expect(isPendingConversationId('srv_realid')).toBe(false)
  })
})
