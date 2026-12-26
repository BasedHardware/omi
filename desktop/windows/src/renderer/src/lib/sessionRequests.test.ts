import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError } from 'axios'

// The chat's and the brain map's requests carry their session's check, which the API client
// asks again after every wait and before every retry (apiClient.test.ts).
const { omiApi, desktopApi } = vi.hoisted(() => ({
  omiApi: { get: vi.fn(), post: vi.fn() },
  desktopApi: { post: vi.fn() }
}))
vi.mock('./apiClient', () => ({ omiApi, desktopApi }))
vi.mock('./firebase', () => ({ auth: { currentUser: null }, onAuthStateChanged: () => () => {} }))

import { callAgentLLM } from './agentLLM'
import { saveDesktopMessage } from './desktopChatMessages'
import { fetchKnowledgeGraph, rebuildKnowledgeGraph } from './knowledgeGraphClient'

const canSend = (): boolean => true
const check = (call: unknown[]): unknown => (call.at(-1) as { __canSend?: unknown }).__canSend

beforeEach(() => {
  vi.clearAllMocks()
  omiApi.get.mockResolvedValue({ data: { nodes: [], edges: [] } })
  omiApi.post.mockResolvedValue({ data: {} })
  desktopApi.post.mockResolvedValue({ data: {} })
})

describe('requests that belong to a session', () => {
  it('saves a chat message with its check', async () => {
    await saveDesktopMessage({ text: 'x', sender: 'human' }, canSend)
    expect(check(omiApi.post.mock.calls[0])).toBe(canSend)
  })

  it('asks the planner, and its second address, with the same check', async () => {
    desktopApi.post.mockRejectedValue(new AxiosError('offline'))
    omiApi.post.mockResolvedValue({ data: '' })
    await callAgentLLM('plan', canSend)
    expect(check(desktopApi.post.mock.calls[0])).toBe(canSend)
    expect(omiApi.post.mock.calls[0][0]).toBe('/v2/messages')
    expect(check(omiApi.post.mock.calls[0])).toBe(canSend)
  })

  it('reads and rebuilds the brain map with its check', async () => {
    await fetchKnowledgeGraph(canSend)
    await rebuildKnowledgeGraph(canSend)
    expect(check(omiApi.get.mock.calls[0])).toBe(canSend)
    expect(check(omiApi.post.mock.calls[0])).toBe(canSend)
  })
})
